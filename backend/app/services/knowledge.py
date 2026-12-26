"""知识库服务：入库、分块、嵌入、检索与溯源。"""

from __future__ import annotations

import hashlib
import json
from collections import Counter

from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationError
from app.core.config import get_settings
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.knowledge import Chunk, Document
from app.services import embeddings, parsing, vectors as vector_store
from app.services.chunking import build_chunks


def _visible_filter(user_id: str | None):
    """租户内可见范围：tenant 级文档所有人可见，private 级仅创建者可见。"""

    return (Document.visibility == "tenant") | (
        (Document.visibility == "private") & (Document.created_by == user_id)
    )


def ingest_file(
    session: Session,
    *,
    filename: str,
    data: bytes,
    title: str | None = None,
    visibility: str = "tenant",
    ocr_fallback: bool = False,
    defer_embedding: bool = False,
) -> Document:
    require_role(session, "member")
    context = require(session)
    visibility = (visibility or "tenant").strip().lower()
    if visibility not in {"tenant", "private"}:
        raise ValidationError("visibility 只能是 tenant 或 private")

    # 解析、分块、逐块嵌入是纯计算加外网调用，8MB 文本实测要几十秒到两分钟。
    # 上面的权限校验已经开了一个事务；如果继续拿着它跑这段时间，PostgreSQL 会在
    # idle_in_transaction_session_timeout（db.py 里设的 60 秒）时把整条连接掐掉，
    # 后面的 flush 直接 500 —— 用户体验就是「传个大文件报服务器错误」。
    # 这里先结束读事务：此刻还没有任何写入，提交不会留下半成品。
    session.commit()

    needs_ocr = False
    try:
        kind, segments = parsing.parse_document(filename, data)
        chunks = build_chunks(segments)
        if not chunks:
            raise parsing.UnsupportedDocument("文档没有可索引的文本内容")
    except parsing.UnsupportedDocument:
        # 扫描件与图片型 PDF 抽不到文本。默认仍然 422（诚实拒绝），
        # 但允许显式 ocr_fallback：先把原文留住并标 needs_ocr，识别后再建索引。
        # 不这样做的话，OCR 根本没有作用对象。
        #
        # 只有 PDF 走这条路：OCR 的实现是「把 PDF 渲染成图再识别」。损坏的
        # docx/xlsx/pptx 即使勾了开关也没有可渲染的页面，硬存成 needs_ocr
        # 只会留下一条永远识别不了的记录。
        if not ocr_fallback or parsing.detect_kind(filename) != "pdf":
            raise
        from app.services import doc as doc_service

        if not doc_service.ocr_provider().available:
            raise
        kind = parsing.detect_kind(filename)
        chunks = []
        needs_ocr = True

    # 大文档不在请求里等嵌入：上游单批 10 条、约 11 块/秒，5000 块要八分钟，
    # 同步必然先撞网关 300 秒读超时（用户看到 504，文档却在后台慢慢算）。
    # 先把结构化结果落库（毫秒级），再由后台线程补齐向量。
    # defer_embedding 供「由其它系统推送、调用方有超时预算」的入口使用
    # （例如 Webhook）：它们不能因为一篇大文档的嵌入而把整条推送卡住。
    deferred = defer_embedding or len(chunks) > get_settings().index_inline_max_chunks
    embedded = None if deferred else (embeddings.embed([chunk.text for chunk in chunks]) if chunks else None)
    document = Document(
        id=new_id("doc"),
        tenant_id=context.tenant_id,
        title=(title or filename or "未命名文档").strip()[:240],
        source_type=kind,
        filename=filename[:240],
        mime="",
        size_bytes=len(data),
        status="needs_ocr" if needs_ocr else "ready",
        chunk_count=len(chunks),
        visibility=visibility,
        created_by=context.user_id,
        sha256=hashlib.sha256(data).hexdigest(),
        embedding_channel=embedded.channel if embedded else "",
    )
    session.add(document)
    session.flush()

    # 原文留存：重解析、版本与换策略重建都依赖它；只在入库时写一次。
    from app.models.doc import DocumentBlob

    session.merge(
        DocumentBlob(
            document_id=document.id,
            tenant_id=context.tenant_id,
            filename=filename[:240],
            content_type="",
            data=data,
        )
    )
    session.flush()

    for ordinal, draft in enumerate(chunks):
        vector = embedded.vectors[ordinal] if (embedded and embedded.vectors) else None
        session.add(
            Chunk(
                id=new_id("chk"),
                tenant_id=context.tenant_id,
                document_id=document.id,
                ordinal=ordinal,
                text=draft.text,
                page=draft.page,
                paragraph=draft.paragraph,
                page_end=draft.page_end,
                paragraph_end=draft.paragraph_end,
                tokens=draft.tokens,
                embedding=json.dumps(vector) if vector else "",
            )
        )
    session.flush()
    # pgvector 的 chunk_vectors 必须显式写入，否则生产检索永远查空表
    vector_store.sync_document_vectors(session, document.id)
    from app.services import audit as audit_service

    audit_service.log(
        session,
        action="knowledge.ingest",
        target=document.title,
        detail={
            "document_id": document.id,
            "source_type": document.source_type,
            "chunks": document.chunk_count,
            "channel": document.embedding_channel,
        },
    )
    if deferred:
        document.status = "indexing"
        session.flush()
        # 先提交，后台线程才看得到这篇文档与它的分块
        session.commit()
        from app.services import indexing

        indexing.submit(document.id, context.tenant_id, context.user_id)
    return document


def ingest_text(
    session: Session,
    *,
    title: str,
    content: str,
    source_type: str = "md",
    visibility: str = "tenant",
) -> Document:
    if not str(content or "").strip():
        raise ValidationError("文档内容不能为空")
    suffix = source_type if source_type in parsing.SUPPORTED else "md"
    return ingest_file(
        session,
        filename=f"{title or 'document'}.{suffix}",
        data=str(content).encode("utf-8"),
        title=title,
        visibility=visibility,
    )


def document_row(doc: Document) -> dict:
    error_text = doc.error or ""
    needs_index = bool(
        doc.chunk_count
        and doc.status == "ready"
        and (
            doc.embedding_channel != "semantic"
            or "索引未完成" in error_text
        )
    )
    return {
        "id": doc.id,
        "title": doc.title,
        "source_type": doc.source_type,
        "filename": doc.filename,
        "size_bytes": doc.size_bytes,
        "status": doc.status,
        "chunk_count": doc.chunk_count,
        "visibility": doc.visibility,
        "embedding_channel": doc.embedding_channel,
        # 失败/部分完成的真实原因要能被界面读到，否则"为什么是关键词"
        # 只能靠翻服务端日志回答。
        "error": error_text[:400],
        # 页面不能只看 channel：局部失败时 channel 已是 semantic，但仍有缺块
        # 需要续跑；由后端给出单一判断，避免前端猜字符串。
        "needs_index": needs_index,
        "created_at": doc.created_at.isoformat(),
    }


def list_documents(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = (
        select(Document)
        .where(Document.tenant_id == context.tenant_id, _visible_filter(context.user_id))
        .order_by(Document.created_at.desc())
    )
    return [document_row(doc) for doc in session.scalars(stmt)]


def get_document(session: Session, document_id: str) -> Document:
    context = require(session)
    row = session.scalars(
        select(Document).where(
            Document.id == str(document_id),
            Document.tenant_id == context.tenant_id,
            _visible_filter(context.user_id),
        )
    ).first()
    if not row:
        raise NotFound("文档不存在")
    return row


def delete_document(session: Session, document_id: str) -> None:
    require_role(session, "admin")
    document = get_document(session, document_id)
    from app.services import audit as audit_service

    audit_service.log(session, action="knowledge.delete", target=document.title, detail={"document_id": document.id})
    for chunk in session.scalars(select(Chunk).where(Chunk.document_id == document.id)):
        session.delete(chunk)
    session.delete(document)
    session.flush()


def search(session: Session, query: str, *, top_k: int = 5) -> dict:
    """检索：有向量走向量余弦，否则关键词打分；两者都明确标注通道。"""

    require_role(session, "member")
    context = require(session)
    value = str(query or "").strip()
    if not value:
        raise ValidationError("query 不能为空")
    top_k = max(1, min(int(top_k or 5), 20))

    stmt = (
        select(Chunk, Document)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.tenant_id == context.tenant_id, _visible_filter(context.user_id))
    )
    rows = list(session.execute(stmt).all())
    if not rows:
        return {"channel": "empty", "reason": "本租户还没有可检索的分块", "hits": [], "top_k": top_k}

    embedded = embeddings.embed([value])
    hits: list[dict] = []
    channel: str
    reason: str = ""

    if embedded.vectors and _pgvector_ready(session):
        pg_hits = _search_pgvector(session, embedded.vectors[0], context.tenant_id, context.user_id, top_k)
        if pg_hits is not None:
            return {"channel": "semantic", "engine": "pgvector", "reason": "", "hits": pg_hits, "top_k": top_k}

    if embedded.vectors:
        query_vector = embedded.vectors[0]
        scored = []
        for chunk, document in rows:
            if not chunk.embedding:
                continue
            try:
                vector = json.loads(chunk.embedding)
            except json.JSONDecodeError:
                continue
            scored.append((embeddings.cosine(query_vector, vector), chunk, document))
        scored.sort(key=lambda item: item[0], reverse=True)
        hits = [_hit(score, chunk, document) for score, chunk, document in scored[:top_k] if score > 0]
        channel = "semantic"
    else:
        channel = "keyword"
        reason = embedded.reason or "关键词检索"
        query_tokens = embeddings.tokenize(value)
        chunk_tokens = [embeddings.tokenize(chunk.text) for chunk, _ in rows]
        doc_freq: Counter = Counter()
        for tokens in chunk_tokens:
            for token in set(tokens):
                doc_freq[token] += 1
        total = max(1, len(rows))
        scored = []
        for (chunk, document), tokens in zip(rows, chunk_tokens):
            counts = Counter(tokens)
            score = 0.0
            for token in set(query_tokens):
                if not counts.get(token):
                    continue
                idf = 1.0 + (total / (1 + doc_freq[token]))
                score += (1 + counts[token] ** 0.5) * idf
            if score > 0:
                scored.append((score, chunk, document))
        scored.sort(key=lambda item: item[0], reverse=True)
        top = scored[:top_k]
        best = top[0][0] if top else 1.0
        hits = [_hit(score / best, chunk, document) for score, chunk, document in top]

    engine = "in-process-cosine" if channel == "semantic" else "keyword"
    return {"channel": channel, "engine": engine, "reason": reason, "hits": hits, "top_k": top_k}


def _pgvector_ready(session: Session) -> bool:
    """只有 PostgreSQL 且迁移已建好 chunk_vectors 才走 pgvector。"""

    try:
        return session.get_bind().dialect.name == "postgresql"
    except Exception:  # noqa: BLE001
        return False


def _search_pgvector(session: Session, vector: list[float], tenant: str, user_id: str | None, top_k: int):
    """pgvector 近邻检索；表不存在或扩展缺失时返回 None 由调用方回退。"""

    literal = "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
    statement = sql_text(
        """
        SELECT c.id, c.document_id, c.ordinal, c.text, c.page, c.page_end,
               c.paragraph, c.paragraph_end, d.title, d.source_type,
               1 - (v.embedding <=> CAST(:vector AS vector)) AS score
        FROM chunk_vectors v
        JOIN chunks c ON c.id = v.chunk_id
        JOIN documents d ON d.id = c.document_id
        WHERE v.tenant_id = :tenant
          AND c.tenant_id = :tenant
          AND (d.visibility = 'tenant' OR (d.visibility = 'private' AND d.created_by = :user_id))
        ORDER BY v.embedding <=> CAST(:vector AS vector)
        LIMIT :limit
        """
    )
    try:
        rows = session.execute(
            statement, {"vector": literal, "tenant": tenant, "user_id": user_id, "limit": top_k}
        ).all()
    except Exception as exc:  # noqa: BLE001 - 未部署 pgvector 时回退进程内计算
        vector_store.warn_pgvector_failure(exc)
        return None

    hits = []
    for row in rows:
        hits.append(
            {
                "document_id": row.document_id,
                "title": row.title,
                "chunk_id": row.id,
                "ordinal": row.ordinal,
                "score": round(float(row.score or 0), 4),
                "page": row.page,
                "page_end": row.page_end,
                "paragraph": row.paragraph,
                "paragraph_end": row.paragraph_end,
                "snippet": row.text if len(row.text) <= 320 else row.text[:320] + "…",
                "source_type": row.source_type,
                "citation": _pg_citation(row.title, row.page, row.page_end, row.paragraph, row.paragraph_end),
            }
        )
    return hits


def _pg_citation(title: str, page, page_end, paragraph, paragraph_end) -> str:
    parts = [title]
    if page is not None:
        parts.append(f"第 {page}-{page_end} 页" if page_end and page_end != page else f"第 {page} 页")
    if paragraph is not None:
        parts.append(
            f"第 {paragraph}-{paragraph_end} 段" if paragraph_end and paragraph_end != paragraph else f"第 {paragraph} 段"
        )
    return " · ".join(parts)


def _hit(score: float, chunk: Chunk, document: Document) -> dict:
    text = chunk.text
    snippet = text if len(text) <= 320 else text[:320] + "…"
    return {
        "document_id": document.id,
        "title": document.title,
        "chunk_id": chunk.id,
        "ordinal": chunk.ordinal,
        "score": round(float(score), 4),
        "page": chunk.page,
        "page_end": chunk.page_end,
        "paragraph": chunk.paragraph,
        "paragraph_end": chunk.paragraph_end,
        "snippet": snippet,
        "source_type": document.source_type,
        "citation": citation_of(document, chunk),
    }


def citation_of(document: Document, chunk: Chunk) -> str:
    parts = [document.title]
    if chunk.page is not None:
        if chunk.page_end is not None and chunk.page_end != chunk.page:
            parts.append(f"第 {chunk.page}-{chunk.page_end} 页")
        else:
            parts.append(f"第 {chunk.page} 页")
    if chunk.paragraph is not None:
        if chunk.paragraph_end is not None and chunk.paragraph_end != chunk.paragraph:
            parts.append(f"第 {chunk.paragraph}-{chunk.paragraph_end} 段")
        else:
            parts.append(f"第 {chunk.paragraph} 段")
    return " · ".join(parts)
