"""RAG 服务：分区、切分策略、标签、嵌入模型、索引任务、混合检索、重排、
上下文组装、拒答决策、引用定位、文档 ACL、知识图谱与评测。

设计边界：
- 既有 `/knowledge/search` 的 `channel`（keyword/semantic/empty）与 `reason` 语义不变，
  混合检索只在双路都可用时新增 `channel="hybrid"`，并额外返回 `fusion` 字段。
- 相关度阈值只影响「答或拒答」的决策，不裁剪返回的 hits，避免改变既有召回行为。
- 重排是「相似度 + 规则」的确定性打分（规则含标签命中与新鲜度），不冒充模型重排；
  真实模型重排在此留插槽，接上真实模型前不写进能力清单。
- 索引重建在原文未留存时基于已存分块文本重组，只重新切分与重算向量，不改写文本内容。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.knowledge import Chunk, Document
from app.models.rag import (
    AclDenial,
    AnswerDecision,
    ChunkStrategy,
    CitationLink,
    ContextBundle,
    DocAcl,
    DocTag,
    DocumentBase,
    EmbeddingModel,
    EvalItem,
    EvalRun,
    EvalSet,
    IndexJob,
    KgEntity,
    KgRelation,
    KnowledgeBase,
    RerankResult,
    RetrievalStrategy,
    RetrievalStrategyVersion,
)
from app.services import embeddings, vectors as vector_store
from app.services import rerank as rerank_service
from app.services.chunking import build_chunks
from app.services.parsing import Segment

CLASSIFICATIONS = ("public", "internal", "confidential", "secret")
CLASSIFICATION_RANK = {name: index for index, name in enumerate(CLASSIFICATIONS)}
# 角色默认密级：owner/admin 可读 confidential，member 只到 internal。
ROLE_CLEARANCE = {"platform_operator": "public", "member": "internal", "admin": "confidential", "owner": "secret"}
SPLITTERS = ("paragraph", "semantic", "table")
DEFAULT_STRATEGY = {
    "id": "",
    "name": "default",
    "keyword_weight": 0.5,
    "vector_weight": 0.5,
    "top_k": 5,
    "min_score": 0.35,
    "min_coverage": 0.25,
    "rerank_enabled": False,
    # 与模型列默认（RetrievalStrategy.refusal_enabled=True）和接口默认保持一致。
    # 这里曾是 False：没有显式建策略的部署（私有化首装就是这种）会把无关问题
    # 也强行作答，评测里表现为 refusal_accuracy=0，是真实的交付风险而非配置口味。
    "refusal_enabled": True,
    "version": 1,
}

# 语义兜底：词面完全对不上时，若绝对余弦仍高于这个值，说明是「换了说法问同一件事」，
# 不该按覆盖率拒答。这是经验值，按语料调整时改这里即可（决策里会回显实际值）。
SEMANTIC_FLOOR = 0.55
# 边界语义带：低于 SEMANTIC_FLOOR 但高于此值时，余弦只说明「可能相关」，不能单独
# 当作答案成立的证据。此时不再前置拒答，而是放行给生成阶段，强制模型只依据命中的
# 原文作答，并在资料不足时明确说不知道。实测 120 题中，三条换用法的正例落在
# 0.488–0.531；库外问题最高 0.617，靠阈值无法线性分开，必须由模型看原文核验。
SEMANTIC_BORDERLINE_FLOOR = 0.45

# 问句里的疑问词与虚词：它们几乎出现在每个查询里，留在覆盖率分母上只会稀释信号。
QUERY_STOPWORDS = frozenset({
    "什么", "怎么", "怎样", "如何", "为何", "是否", "哪些", "哪个", "多少", "几个",
    "请问", "一下", "可以", "能否", "的是", "是多", "不是", "是不", "时候", "现在",
    "一个", "这个", "那个", "我们", "你们", "他们", "以及",
})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(session: Session, action: str, target: str = "", detail=None, status: str = "ok") -> None:
    from app.services import audit as audit_service

    audit_service.log(session, action=action, target=target, detail=detail or {}, status=status)


def _text(value: str, name: str, limit: int) -> str:
    result = str(value or "").strip()
    if not result:
        raise ValidationError(f"{name}不能为空")
    return result[:limit]


def _classification(value: str) -> str:
    name = str(value or "internal").strip().lower()
    if name not in CLASSIFICATION_RANK:
        raise ValidationError(f"密级只能是 {'/'.join(CLASSIFICATIONS)}")
    return name


def _slug(name: str) -> str:
    plain = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if plain:
        return plain[:60]
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:10]


def _visible(user_id: str | None):
    """与既有知识库可见性一致：tenant 全员可见，private 仅创建者。"""

    return (Document.visibility == "tenant") | (
        (Document.visibility == "private") & (Document.created_by == user_id)
    )


# ---------------------------------------------------------------- 知识库分区
def create_base(
    session: Session,
    *,
    name: str,
    department: str = "",
    classification: str = "internal",
    description: str = "",
    slug: str = "",
) -> KnowledgeBase:
    require_role(session, "admin")
    ctx = require(session)
    title = _text(name, "知识库名称", 160)
    exists = session.scalars(
        select(KnowledgeBase).where(KnowledgeBase.tenant_id == ctx.tenant_id, KnowledgeBase.name == title)
    ).first()
    if exists:
        raise Conflict("同名知识库已存在")
    row = KnowledgeBase(
        id=new_id("kbs"),
        tenant_id=ctx.tenant_id,
        name=title,
        slug=(slug or _slug(title))[:80],
        department=str(department or "")[:80],
        classification=_classification(classification),
        description=str(description or "")[:2000],
        status="active",
        created_by=ctx.user_id or "",
    )
    session.add(row)
    session.flush()
    _audit(
        session,
        "kb.create",
        title,
        {"base_id": row.id, "department": row.department, "classification": row.classification},
    )
    return row


def base_row(session: Session, row: KnowledgeBase) -> dict:
    documents = session.scalars(
        select(DocumentBase).where(DocumentBase.tenant_id == row.tenant_id, DocumentBase.base_id == row.id)
    ).all()
    strategy = session.scalars(
        select(ChunkStrategy).where(
            ChunkStrategy.tenant_id == row.tenant_id,
            ChunkStrategy.base_id == row.id,
            ChunkStrategy.is_active.is_(True),
        )
    ).first()
    return {
        "id": row.id,
        "name": row.name,
        "slug": row.slug,
        "department": row.department,
        "classification": row.classification,
        "description": row.description,
        "status": row.status,
        "document_count": len(documents),
        "chunk_strategy": strategy_row(strategy) if strategy else None,
        "created_at": row.created_at.isoformat(),
    }


def list_bases(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.tenant_id == ctx.tenant_id)
        .order_by(KnowledgeBase.created_at.desc())
    )
    return [base_row(session, row) for row in rows]


def get_base(session: Session, base_id: str) -> KnowledgeBase:
    require_role(session, "member")
    ctx = require(session)
    row = session.scalars(
        select(KnowledgeBase).where(KnowledgeBase.id == str(base_id), KnowledgeBase.tenant_id == ctx.tenant_id)
    ).first()
    if not row:
        raise NotFound("知识库不存在")
    return row


def attach_document(session: Session, document_id: str, base_id: str) -> None:
    require_role(session, "member")
    ctx = require(session)
    get_base(session, base_id)
    document = session.scalars(
        select(Document).where(Document.id == str(document_id), Document.tenant_id == ctx.tenant_id)
    ).first()
    if not document:
        raise NotFound("文档不存在")
    row = session.get(DocumentBase, document.id)
    if row is None:
        session.add(DocumentBase(document_id=document.id, tenant_id=ctx.tenant_id, base_id=str(base_id)))
    else:
        row.base_id = str(base_id)
    session.flush()


# ---------------------------------------------------------------- 切分策略
def strategy_row(row: ChunkStrategy | None) -> dict:
    if row is None:
        return {}
    return {
        "id": row.id,
        "base_id": row.base_id,
        "name": row.name,
        "max_chars": row.max_chars,
        "overlap": row.overlap,
        "min_chunk": row.min_chunk,
        "splitter": row.splitter,
        "version": row.version,
        "is_active": row.is_active,
    }


def set_chunk_strategy(
    session: Session,
    base_id: str,
    *,
    max_chars: int = 700,
    overlap: int = 120,
    min_chunk: int = 40,
    splitter: str = "paragraph",
    name: str = "",
) -> ChunkStrategy:
    require_role(session, "admin")
    ctx = require(session)
    base = get_base(session, base_id)
    max_chars = int(max_chars)
    overlap = int(overlap)
    min_chunk = int(min_chunk)
    if not 100 <= max_chars <= 4000:
        raise ValidationError("max_chars 必须在 100–4000 之间")
    if not 0 <= overlap < max_chars:
        raise ValidationError("overlap 必须 ≥0 且小于 max_chars")
    if not 0 <= min_chunk <= max_chars:
        raise ValidationError("min_chunk 必须在 0–max_chars 之间")
    if splitter not in SPLITTERS:
        raise ValidationError(f"splitter 只能是 {'/'.join(SPLITTERS)}")

    row = session.scalars(
        select(ChunkStrategy).where(
            ChunkStrategy.tenant_id == ctx.tenant_id,
            ChunkStrategy.base_id == base.id,
            ChunkStrategy.is_active.is_(True),
        )
    ).first()
    if row is None:
        row = ChunkStrategy(
            id=new_id("cks"),
            tenant_id=ctx.tenant_id,
            base_id=base.id,
            name=(name or "default")[:120],
            max_chars=max_chars,
            overlap=overlap,
            min_chunk=min_chunk,
            splitter=splitter,
            version=1,
            is_active=True,
        )
        session.add(row)
    else:
        row.max_chars = max_chars
        row.overlap = overlap
        row.min_chunk = min_chunk
        row.splitter = splitter
        row.name = (name or row.name)[:120]
        row.version += 1
    session.flush()
    _audit(
        session,
        "kb.chunk_strategy.update",
        base.name,
        {"base_id": base.id, "version": row.version, "max_chars": max_chars, "overlap": overlap, "splitter": splitter},
    )
    return row


def get_chunk_strategy(session: Session, base_id: str) -> dict:
    get_base(session, base_id)
    ctx = require(session)
    row = session.scalars(
        select(ChunkStrategy).where(
            ChunkStrategy.tenant_id == ctx.tenant_id,
            ChunkStrategy.base_id == str(base_id),
            ChunkStrategy.is_active.is_(True),
        )
    ).first()
    if row is None:
        return {
            "base_id": str(base_id),
            "max_chars": 700,
            "overlap": 120,
            "min_chunk": 40,
            "splitter": "paragraph",
            "version": 0,
            "is_default": True,
        }
    return {**strategy_row(row), "is_default": False}


# ---------------------------------------------------------------- 标签
def add_tags(session: Session, document_id: str, tags: list[str], *, source: str = "manual") -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    document = session.scalars(
        select(Document).where(Document.id == str(document_id), Document.tenant_id == ctx.tenant_id, _visible(ctx.user_id))
    ).first()
    if not document:
        raise NotFound("文档不存在")
    cleaned: list[str] = []
    for raw in tags or []:
        value = str(raw or "").strip()[:80]
        if value and value not in cleaned:
            cleaned.append(value)
    if not cleaned:
        raise ValidationError("至少要有一个非空标签")
    if len(cleaned) > 20:
        raise ValidationError("单次最多标注 20 个标签")
    existing = {
        row.tag: row
        for row in session.scalars(
            select(DocTag).where(DocTag.tenant_id == ctx.tenant_id, DocTag.document_id == document.id)
        )
    }
    for tag in cleaned:
        row = existing.get(tag)
        if row is None:
            session.add(
                DocTag(
                    id=new_id("tag"),
                    tenant_id=ctx.tenant_id,
                    document_id=document.id,
                    tag=tag,
                    source=source[:24],
                    created_by=ctx.user_id or "",
                )
            )
        else:
            row.source = source[:24]
    session.flush()
    _audit(session, "doc.tag.update", document.title, {"document_id": document.id, "tags": cleaned, "source": source})
    return list_tags(session, document.id)


def list_tags(session: Session, document_id: str) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(DocTag)
        .where(DocTag.tenant_id == ctx.tenant_id, DocTag.document_id == str(document_id))
        .order_by(DocTag.tag)
    )
    return [
        {"tag": row.tag, "source": row.source, "created_by": row.created_by, "created_at": row.created_at.isoformat()}
        for row in rows
    ]


# ---------------------------------------------------------------- 嵌入模型
def embedding_model_row(row: EmbeddingModel) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "dimension": row.dimension,
        "batch_size": row.batch_size,
        "normalize": row.normalize,
        "version": row.version,
        "status": row.status,
        "is_default": row.is_default,
    }


def upsert_embedding_model(
    session: Session,
    *,
    name: str,
    provider: str = "platform",
    dimension: int = 0,
    batch_size: int = 16,
    normalize: bool = True,
    version: str = "v1",
    is_default: bool = False,
) -> EmbeddingModel:
    require_role(session, "admin")
    ctx = require(session)
    title = _text(name, "模型名称", 120)
    dimension = int(dimension)
    batch_size = int(batch_size)
    if not 0 <= dimension <= 8192:
        raise ValidationError("dimension 必须在 0–8192 之间")
    if not 1 <= batch_size <= 256:
        raise ValidationError("batch_size 必须在 1–256 之间")
    row = session.scalars(
        select(EmbeddingModel).where(EmbeddingModel.tenant_id == ctx.tenant_id, EmbeddingModel.name == title)
    ).first()
    if row is None:
        row = EmbeddingModel(id=new_id("emb"), tenant_id=ctx.tenant_id, name=title)
        session.add(row)
    row.provider = str(provider or "platform")[:64]
    row.dimension = dimension
    row.batch_size = batch_size
    row.normalize = bool(normalize)
    row.version = str(version or "v1")[:40]
    row.status = "active"
    if is_default:
        for other in session.scalars(
            select(EmbeddingModel).where(EmbeddingModel.tenant_id == ctx.tenant_id)
        ):
            other.is_default = False
        row.is_default = True
    session.flush()
    _audit(
        session,
        "kb.embedding_model.update",
        title,
        {"model_id": row.id, "dimension": dimension, "version": row.version, "is_default": row.is_default},
    )
    return row


def list_embedding_models(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(EmbeddingModel)
        .where(EmbeddingModel.tenant_id == ctx.tenant_id)
        .order_by(EmbeddingModel.is_default.desc(), EmbeddingModel.name)
    )
    return [embedding_model_row(row) for row in rows]


# ---------------------------------------------------------------- 索引任务
def index_job_row(row: IndexJob) -> dict:
    return {
        "id": row.id,
        "base_id": row.base_id,
        "document_id": row.document_id,
        "kind": row.kind,
        "status": row.status,
        "progress": row.progress,
        "total": row.total,
        "processed": row.processed,
        "error": row.error,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def _documents_in_scope(session: Session, tenant_id: str, base_id: str, document_id: str) -> list[Document]:
    if document_id:
        rows = [session.get(Document, document_id)]
        return [row for row in rows if row is not None and row.tenant_id == tenant_id]
    if base_id:
        ids = [
            row.document_id
            for row in session.scalars(
                select(DocumentBase).where(DocumentBase.tenant_id == tenant_id, DocumentBase.base_id == base_id)
            )
        ]
        if not ids:
            return []
        return list(
            session.scalars(select(Document).where(Document.tenant_id == tenant_id, Document.id.in_(ids)))
        )
    return list(session.scalars(select(Document).where(Document.tenant_id == tenant_id)))


def reindex(
    session: Session, *, base_id: str = "", document_id: str = "", kind: str = "base"
) -> IndexJob:
    """重建索引：按当前切分策略重新分块并重算向量。

    原文未留存时，用已存分块文本按顺序重组成段落再切分——文本内容不变，
    只是按新预算重新分块；这一点在返回体的 `note` 里写明。
    """

    require_role(session, "admin")
    ctx = require(session)
    if base_id:
        base = get_base(session, base_id)
        strategy = session.scalars(
            select(ChunkStrategy).where(
                ChunkStrategy.tenant_id == ctx.tenant_id,
                ChunkStrategy.base_id == base.id,
                ChunkStrategy.is_active.is_(True),
            )
        ).first()
        max_chars = strategy.max_chars if strategy else 700
        overlap = strategy.overlap if strategy else 120
    else:
        max_chars, overlap = 700, 120

    documents = _documents_in_scope(session, ctx.tenant_id, base_id, document_id)
    job = IndexJob(
        id=new_id("idx"),
        tenant_id=ctx.tenant_id,
        base_id=base_id,
        document_id=document_id,
        kind=kind if document_id == "" else "document",
        status="running",
        progress=0,
        total=len(documents),
        processed=0,
        started_at=_now(),
        created_by=ctx.user_id or "",
    )
    session.add(job)
    session.flush()

    chunks_total = 0
    try:
        for document in documents:
            old = list(
                session.scalars(select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal))
            )
            text = "\n\n".join(chunk.text for chunk in old).strip()
            for chunk in old:
                session.delete(chunk)
            session.flush()
            if not text:
                job.processed += 1
                continue
            segments = [
                Segment(text=part.strip(), page=None, paragraph=index + 1)
                for index, part in enumerate(paragraph for paragraph in text.split("\n\n") if paragraph.strip())
            ]
            drafts = build_chunks(segments, max_chars=max_chars, overlap=overlap)
            embedded = embeddings.embed([draft.text for draft in drafts])
            for ordinal, draft in enumerate(drafts):
                vector = embedded.vectors[ordinal] if embedded.vectors else None
                session.add(
                    Chunk(
                        id=new_id("chk"),
                        tenant_id=ctx.tenant_id,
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
            document.chunk_count = len(drafts)
            document.embedding_channel = embedded.channel
            chunks_total += len(drafts)
            job.processed += 1
            job.progress = int(job.processed * 100 / max(1, job.total))
            session.flush()
            vector_store.sync_document_vectors(session, document.id)
        job.status = "succeeded"
        job.progress = 100
    except Exception as exc:  # noqa: BLE001 - 失败要落库并保留原因
        job.status = "failed"
        job.error = f"{exc.__class__.__name__}: {exc}"[:400]
    job.finished_at = _now()
    session.flush()
    _audit(
        session,
        "kb.reindex",
        base_id or document_id or "all",
        {
            "job_id": job.id,
            "documents": job.processed,
            "chunks": chunks_total,
            "max_chars": max_chars,
            "status": job.status,
        },
    )
    return job


def get_index_job(session: Session, job_id: str) -> dict:
    require_role(session, "member")
    ctx = require(session)
    row = session.scalars(
        select(IndexJob).where(IndexJob.id == str(job_id), IndexJob.tenant_id == ctx.tenant_id)
    ).first()
    if not row:
        raise NotFound("索引任务不存在")
    return {**index_job_row(row), "note": "重建基于已存分块文本按新策略重切分，文本内容不变"}


# ---------------------------------------------------------------- 检索策略
def strategy_public(row: RetrievalStrategy) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "keyword_weight": row.keyword_weight,
        "vector_weight": row.vector_weight,
        "top_k": row.top_k,
        "min_score": row.min_score,
        "min_coverage": row.min_coverage,
        "rerank_enabled": row.rerank_enabled,
        "refusal_enabled": row.refusal_enabled,
        "active_version": row.active_version,
        "status": row.status,
    }


def _validate_strategy(
    keyword_weight: float, vector_weight: float, top_k: int, min_score: float,
    min_coverage: float = 0.25,
) -> tuple[float, float, int, float, float]:
    keyword_weight = float(keyword_weight)
    vector_weight = float(vector_weight)
    top_k = int(top_k)
    min_score = float(min_score)
    min_coverage = float(min_coverage)
    if not (0 <= keyword_weight <= 1) or not (0 <= vector_weight <= 1):
        raise ValidationError("权重必须在 0–1 之间")
    if keyword_weight + vector_weight <= 0:
        raise ValidationError("两路权重不能同时为 0")
    if not 1 <= top_k <= 20:
        raise ValidationError("top_k 必须在 1–20 之间")
    if not 0 <= min_score <= 1:
        raise ValidationError("min_score 必须在 0–1 之间")
    if not 0 <= min_coverage <= 1:
        raise ValidationError("min_coverage 必须在 0–1 之间")
    return keyword_weight, vector_weight, top_k, min_score, min_coverage


def create_strategy(
    session: Session,
    *,
    name: str,
    keyword_weight: float = 0.5,
    vector_weight: float = 0.5,
    top_k: int = 5,
    min_score: float = 0.35,
    min_coverage: float = 0.25,
    rerank_enabled: bool = True,
    refusal_enabled: bool = True,
) -> RetrievalStrategy:
    require_role(session, "admin")
    ctx = require(session)
    title = _text(name, "策略名称", 120)
    keyword_weight, vector_weight, top_k, min_score, min_coverage = _validate_strategy(
        keyword_weight, vector_weight, top_k, min_score, min_coverage
    )
    row = RetrievalStrategy(
        id=new_id("rts"),
        tenant_id=ctx.tenant_id,
        name=title,
        keyword_weight=keyword_weight,
        vector_weight=vector_weight,
        top_k=top_k,
        min_score=min_score,
        min_coverage=min_coverage,
        rerank_enabled=bool(rerank_enabled),
        refusal_enabled=bool(refusal_enabled),
        active_version=1,
        status="active",
    )
    session.add(row)
    session.flush()
    session.add(
        RetrievalStrategyVersion(
            id=new_id("rtv"),
            tenant_id=ctx.tenant_id,
            strategy_id=row.id,
            version=1,
            config_json=json.dumps(strategy_public(row), ensure_ascii=False),
            rollout_percent=100,
            status="active",
        )
    )
    session.flush()
    _audit(session, "rag.strategy.update", title, {"strategy_id": row.id, "action": "create", "config": strategy_public(row)})
    return row


def list_strategies(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(RetrievalStrategy)
        .where(RetrievalStrategy.tenant_id == ctx.tenant_id)
        .order_by(RetrievalStrategy.created_at)
    )
    return [strategy_public(row) for row in rows]


def get_strategy(session: Session, strategy_id: str) -> RetrievalStrategy:
    require_role(session, "member")
    ctx = require(session)
    row = session.scalars(
        select(RetrievalStrategy).where(
            RetrievalStrategy.id == str(strategy_id), RetrievalStrategy.tenant_id == ctx.tenant_id
        )
    ).first()
    if not row:
        raise NotFound("检索策略不存在")
    return row


def update_strategy(
    session: Session,
    strategy_id: str,
    *,
    keyword_weight: float | None = None,
    vector_weight: float | None = None,
    top_k: int | None = None,
    min_score: float | None = None,
    min_coverage: float | None = None,
    rerank_enabled: bool | None = None,
    refusal_enabled: bool | None = None,
) -> RetrievalStrategy:
    require_role(session, "admin")
    ctx = require(session)
    row = get_strategy(session, strategy_id)
    before_rerank = row.rerank_enabled
    keyword_weight, vector_weight, top_k, min_score, min_coverage = _validate_strategy(
        row.keyword_weight if keyword_weight is None else keyword_weight,
        row.vector_weight if vector_weight is None else vector_weight,
        row.top_k if top_k is None else top_k,
        row.min_score if min_score is None else min_score,
        row.min_coverage if min_coverage is None else min_coverage,
    )
    row.keyword_weight = keyword_weight
    row.vector_weight = vector_weight
    row.top_k = top_k
    row.min_score = min_score
    row.min_coverage = min_coverage
    if rerank_enabled is not None:
        row.rerank_enabled = bool(rerank_enabled)
    if refusal_enabled is not None:
        row.refusal_enabled = bool(refusal_enabled)
    row.active_version += 1
    session.add(
        RetrievalStrategyVersion(
            id=new_id("rtv"),
            tenant_id=ctx.tenant_id,
            strategy_id=row.id,
            version=row.active_version,
            config_json=json.dumps(strategy_public(row), ensure_ascii=False),
            rollout_percent=100,
            status="active",
        )
    )
    session.flush()
    _audit(
        session,
        "rag.strategy.update",
        row.name,
        {"strategy_id": row.id, "version": row.active_version, "config": strategy_public(row)},
    )
    if rerank_enabled is not None and bool(rerank_enabled) != before_rerank:
        _audit(
            session,
            "rag.rerank.config",
            row.name,
            {"strategy_id": row.id, "enabled": row.rerank_enabled, "mode": "rule+similarity"},
        )
    return row


def rollout(session: Session, strategy_id: str, *, version: int, percent: int) -> dict:
    """灰度：给指定版本设置放量比例；100% 时把该版本配置应用到策略本体。"""

    require_role(session, "admin")
    ctx = require(session)
    row = get_strategy(session, strategy_id)
    version = int(version)
    percent = int(percent)
    if not 0 <= percent <= 100:
        raise ValidationError("percent 必须在 0–100 之间")
    target = session.scalars(
        select(RetrievalStrategyVersion).where(
            RetrievalStrategyVersion.tenant_id == ctx.tenant_id,
            RetrievalStrategyVersion.strategy_id == row.id,
            RetrievalStrategyVersion.version == version,
        )
    ).first()
    if target is None:
        raise NotFound("策略版本不存在")
    target.rollout_percent = percent
    target.status = "active" if percent > 0 else "paused"
    if percent == 100:
        config = json.loads(target.config_json or "{}")
        row.keyword_weight = float(config.get("keyword_weight", row.keyword_weight))
        row.vector_weight = float(config.get("vector_weight", row.vector_weight))
        row.top_k = int(config.get("top_k", row.top_k))
        row.min_score = float(config.get("min_score", row.min_score))
        row.rerank_enabled = bool(config.get("rerank_enabled", row.rerank_enabled))
        row.refusal_enabled = bool(config.get("refusal_enabled", row.refusal_enabled))
        row.active_version = version
    session.flush()
    _audit(
        session,
        "rag.strategy.rollout",
        row.name,
        {"strategy_id": row.id, "version": version, "percent": percent, "applied": percent == 100},
    )
    return {
        "strategy_id": row.id,
        "version": version,
        "rollout_percent": percent,
        "active_version": row.active_version,
        "applied": percent == 100,
        "note": "灰度按 tenant+user 哈希取模选版本；100% 才把版本配置写回策略本体",
    }


def _resolve_strategy(session: Session, strategy_id: str | None) -> dict:
    ctx = require(session)
    row = None
    if strategy_id:
        row = get_strategy(session, strategy_id)
    else:
        row = session.scalars(
            select(RetrievalStrategy)
            .where(RetrievalStrategy.tenant_id == ctx.tenant_id, RetrievalStrategy.status == "active")
            .order_by(RetrievalStrategy.created_at)
        ).first()
    if row is None:
        return dict(DEFAULT_STRATEGY)
    selected = row.active_version
    versions = list(
        session.scalars(
            select(RetrievalStrategyVersion).where(
                RetrievalStrategyVersion.tenant_id == ctx.tenant_id,
                RetrievalStrategyVersion.strategy_id == row.id,
            )
        )
    )
    bucket = int(hashlib.sha256(f"{ctx.tenant_id}:{ctx.user_id or ''}".encode()).hexdigest(), 16) % 100
    for version in sorted(versions, key=lambda item: item.version, reverse=True):
        if version.status == "active" and bucket < version.rollout_percent:
            selected = version.version
            break
    config = dict(strategy_public(row))
    chosen = next((item for item in versions if item.version == selected), None)
    if chosen is not None and selected != row.active_version:
        try:
            config.update(json.loads(chosen.config_json or "{}"))
        except json.JSONDecodeError:
            pass
    config["version"] = selected
    return config


# ---------------------------------------------------------------- 混合检索
def _candidates(session: Session, tenant_id: str, user_id: str | None):
    return list(
        session.execute(
            select(Chunk, Document)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.tenant_id == tenant_id, _visible(user_id))
        ).all()
    )


def _normalize(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    best = max(scores.values())
    if best <= 0:
        return {}
    return {key: value / best for key, value in scores.items()}


def _keyword_scores(query: str, rows) -> dict[str, float]:
    query_tokens = embeddings.tokenize(query)
    if not query_tokens:
        return {}
    chunk_tokens = {chunk.id: embeddings.tokenize(chunk.text) for chunk, _ in rows}
    doc_freq: Counter = Counter()
    for tokens in chunk_tokens.values():
        for token in set(tokens):
            doc_freq[token] += 1
    total = max(1, len(rows))
    scores: dict[str, float] = {}
    for chunk, _ in rows:
        counts = Counter(chunk_tokens[chunk.id])
        score = 0.0
        for token in set(query_tokens):
            if not counts.get(token):
                continue
            idf = 1.0 + (total / (1 + doc_freq[token]))
            score += (1 + counts[token] ** 0.5) * idf
        if score > 0:
            scores[chunk.id] = score
    return scores


def _coverage_scores(query: str, rows) -> dict[str, float]:
    """查询词在分块里的 IDF 加权覆盖率（0–1 绝对量）。

    为什么拒答不能用融合分：`fuse()` 会按「本次查询的最高分」归一化，
    任何问题（包括知识库里根本没有的事）头名都接近 1.0，拿它比阈值等于没有阈值。
    覆盖率衡量的是「这个问题有多少内容词真的出现在文档里」，与名次无关：
    问「火星殖民地税率」时，火星/殖民/税率 这些词在库里一次都不出现，覆盖率就掉到底。

    分母用 idf 加权，避免「的」「是」这类高频词把无关问题抬上去；
    疑问词与虚词先在 QUERY_STOPWORDS 里剔掉。
    """
    tokens = [token for token in embeddings.tokenize(query) if token not in QUERY_STOPWORDS]
    if not tokens:
        tokens = embeddings.tokenize(query)
    unique = list(dict.fromkeys(tokens))
    if not unique:
        return {}
    chunk_tokens = {chunk.id: Counter(embeddings.tokenize(chunk.text)) for chunk, _ in rows}
    doc_freq: Counter = Counter()
    for counts in chunk_tokens.values():
        for token in counts:
            doc_freq[token] += 1
    total = max(1, len(rows))
    weights = {token: 1.0 + math.log(total / (1 + doc_freq.get(token, 0))) for token in unique}
    mass = sum(weights.values()) or 1.0
    scores: dict[str, float] = {}
    for chunk_id, counts in chunk_tokens.items():
        matched = sum(weight for token, weight in weights.items() if counts.get(token))
        if matched > 0:
            scores[chunk_id] = round(min(1.0, matched / mass), 4)
    return scores


def _pgvector_scores(
    session: Session, vector: list[float], chunk_ids: list[str]
) -> dict[str, float] | None:
    """用 pgvector 算余弦相似度（1 - 距离），失败或不适用时返回 None 由调用方兜底。

    走库的理由：HNSW 索引建在库里，Python 逐条算在十万级分块上会拖垮单个请求。
    这里仍按候选集精确打分，结果与 Python 余弦一致，过滤条件也与调用方相同；
    「ANN 预筛 + ACL 后置求交」属于后续优化，不在这一版偷换语义。
    """

    if not chunk_ids:
        return None
    try:
        if session.get_bind().dialect.name != "postgresql":
            return None
    except Exception as exc:  # noqa: BLE001
        vector_store.warn_pgvector_failure(exc)
        return None

    literal = "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
    try:
        found = session.execute(
            sql_text(
                "SELECT chunk_id, 1 - (embedding <=> CAST(:vector AS vector)) AS score "
                "FROM chunk_vectors WHERE chunk_id = ANY(:ids)"
            ),
            {"vector": literal, "ids": chunk_ids},
        ).all()
    except Exception as exc:  # noqa: BLE001 - 扩展或表缺失时回退
        vector_store.warn_pgvector_failure(exc)
        return None
    if not found:
        return None
    return {row.chunk_id: float(row.score) for row in found if row.score and float(row.score) > 0}


def _vector_scores(
    query: str, rows, session: Session | None = None
) -> tuple[dict[str, float], str, str]:
    """向量召回。返回 (分数, 不可用原因, 引擎标识)。"""

    embedded = embeddings.embed([query])
    if not embedded.vectors:
        return {}, embedded.reason or "未配置嵌入模型，仅使用关键词通道", ""
    query_vector = embedded.vectors[0]

    if session is not None:
        from_db = _pgvector_scores(session, query_vector, [chunk.id for chunk, _ in rows])
        if from_db is not None:
            return from_db, "", "pgvector"

    scores: dict[str, float] = {}
    for chunk, _ in rows:
        if not chunk.embedding:
            continue
        try:
            vector = json.loads(chunk.embedding)
        except json.JSONDecodeError:
            continue
        value = embeddings.cosine(query_vector, vector)
        if value > 0:
            scores[chunk.id] = value
    return scores, "", "in-process-cosine"


def fuse(
    keyword: dict[str, float],
    vector: dict[str, float],
    *,
    keyword_weight: float = 0.5,
    vector_weight: float = 0.5,
    limit: int = 5,
) -> list[tuple[str, float, str]]:
    """把两路归一化后加权合并；只有一路时把该路权重重标为 1，避免整体分数被压低。"""

    keyword_norm = _normalize(keyword)
    vector_norm = _normalize(vector)
    if keyword_norm and not vector_norm:
        keyword_weight, vector_weight = 1.0, 0.0
    elif vector_norm and not keyword_norm:
        keyword_weight, vector_weight = 0.0, 1.0
    total = keyword_weight + vector_weight
    if total <= 0:
        return []
    keyword_weight, vector_weight = keyword_weight / total, vector_weight / total
    merged: dict[str, tuple[float, str]] = {}
    for chunk_id, score in keyword_norm.items():
        merged[chunk_id] = (score * keyword_weight, "keyword")
    for chunk_id, score in vector_norm.items():
        previous = merged.get(chunk_id)
        if previous:
            merged[chunk_id] = (previous[0] + score * vector_weight, "both")
        else:
            merged[chunk_id] = (score * vector_weight, "vector")
    ordered = sorted(merged.items(), key=lambda item: item[1][0], reverse=True)
    return [(chunk_id, round(score, 6), matched) for chunk_id, (score, matched) in ordered[:limit]]


def _acl_denied(session: Session, ctx, documents: dict[str, Document]) -> set[str]:
    """ACL 判定：无规则默认可见；有规则则必须命中角色/部门/用户之一。"""

    rows = list(
        session.scalars(select(DocAcl).where(DocAcl.tenant_id == ctx.tenant_id)).all()
    )
    if not rows:
        return set()
    by_document: dict[str, list[DocAcl]] = {}
    for row in rows:
        by_document.setdefault(row.document_id, []).append(row)
    denied: set[str] = set()
    clearance = CLASSIFICATION_RANK.get(ROLE_CLEARANCE.get(ctx.role or "", "internal"), 1)
    # 部门是「用户属性」而不是令牌内容（人会被调岗，令牌不该跟着失效），
    # TenantContext 里因此没有 department。早期实现直接 getattr(ctx,"department","")
    # 取到空串，部门规则永远匹配不上——按部门授权的文档会对所有人静默隐藏，
    # 包括创建者和租户管理员。这里按需回查一次属性表。
    department = _department_of(session, ctx) if any(
        rule.subject_type == "department" for rules in by_document.values() for rule in rules
    ) else ""
    for document_id, rules in by_document.items():
        document = documents.get(document_id)
        if document is None:
            continue
        allowed = False
        for rule in rules:
            if CLASSIFICATION_RANK.get(rule.classification_min, 0) > clearance:
                continue
            if rule.subject_type == "role" and rule.subject == (ctx.role or ""):
                allowed = True
            elif rule.subject_type == "user" and rule.subject == (ctx.user_id or ""):
                allowed = True
            elif rule.subject_type == "department" and department and rule.subject.strip() == department:
                allowed = True
            if allowed:
                break
        if not allowed:
            denied.add(document_id)
            session.add(
                AclDenial(
                    id=new_id("acd"),
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id or "",
                    document_id=document_id,
                    reason="ACL 未授权该主体读取",
                )
            )
    if denied:
        session.flush()
        _audit(session, "rag.acl.denied", ",".join(sorted(denied))[:200], {"documents": sorted(denied)})
    return denied


def _department_of(session: Session, ctx) -> str:
    """按用户属性解析当前用户部门；没有属性记录时返回空串。"""

    if ctx.user_id is None:
        return ""
    from app.models.admin_dev import UserAttribute

    value = session.scalar(
        select(UserAttribute.department).where(
            UserAttribute.tenant_id == ctx.tenant_id,
            UserAttribute.user_id == str(ctx.user_id),
        )
    )
    return (value or "").strip()


def _hit_row(chunk: Chunk, document: Document, score: float, matched_by: str) -> dict:
    text = chunk.text
    snippet = text if len(text) <= 320 else text[:320] + "…"
    parts = [document.title]
    if chunk.page is not None:
        parts.append(f"第 {chunk.page} 页" if chunk.page_end in (None, chunk.page) else f"第 {chunk.page}-{chunk.page_end} 页")
    if chunk.paragraph is not None:
        parts.append(
            f"第 {chunk.paragraph} 段"
            if chunk.paragraph_end in (None, chunk.paragraph)
            else f"第 {chunk.paragraph}-{chunk.paragraph_end} 段"
        )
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
        "citation": " · ".join(parts),
        "matched_by": matched_by,
        "deep_link": f"/#/knowledge?doc={document.id}&chunk={chunk.id}",
    }


def _semantic_evidence(
    similarity: float | None, coverage: float | None, min_coverage: float
) -> tuple[bool, bool]:
    """联合词面覆盖与绝对余弦，返回 (是否放行, 是否必须由模型核验原文)。

    只赔一个固定阈值会被两类样本夹住：换说法的正例余弦不一定高，而谈同一主题但
    问具体事实的库外题余弦也可能偏高。因此把余弦分成高置信与边界两档：
    - 强语义或词面覆盖足：放行；词面不足时仍标记需要核验；
    - 边界语义：放行但必须核验；
    - 其余：交给前置拒答。
    """

    if similarity is None:
        return False, False
    low_coverage = coverage is not None and min_coverage > 0 and coverage < min_coverage
    if similarity >= SEMANTIC_FLOOR:
        return True, low_coverage
    if similarity >= SEMANTIC_BORDERLINE_FLOOR:
        return True, True
    return False, False


def _rule_score(session: Session, ctx, document: Document, query: str) -> float:
    tokens = set(embeddings.tokenize(query))
    tags = [
        row.tag
        for row in session.scalars(
            select(DocTag).where(DocTag.tenant_id == ctx.tenant_id, DocTag.document_id == document.id)
        )
    ]
    overlap = len({tag for tag in tags if tag.lower() in tokens or any(token in tag.lower() for token in tokens)})
    tag_part = min(1.0, overlap / 2) if tags else 0.0
    updated = document.updated_at
    if updated is not None and updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    fresh = 1.0 if updated and (_now() - updated) <= timedelta(days=30) else 0.0
    return round(tag_part * 0.7 + fresh * 0.3, 4)


def _rerank(
    session: Session,
    ctx,
    search_id: str,
    hits: list[dict],
    documents: dict[str, Document],
    query: str,
    mode: str = "rules",
):
    """规则分（默认）或模型打分。

    模型不可用/解析失败时回落规则，并把原因写进 meta——绝不把「没打分」当成 0 分。
    """

    requested = rerank_service.resolve_mode(mode)
    model_scores: dict[str, float] = {}
    meta: dict = {"mode": requested, "applied": False, "reason": ""}
    if requested == "model" and hits:
        try:
            model_scores, meta = rerank_service.score_hits(session, query, hits)
            meta["applied"] = True
        except Exception as exc:  # noqa: BLE001
            meta = {
                "mode": "rules",
                "requested": "model",
                "applied": False,
                "reason": f"{exc.__class__.__name__}: {str(exc)[:120]}",
            }
    used_mode = "model" if model_scores else "rules"

    for hit in hits:
        document = documents.get(hit["document_id"])
        rule = _rule_score(session, ctx, document, query) if document else 0.0
        hit["rule_score"] = rule
        model_score = model_scores.get(hit["chunk_id"])
        hit["model_score"] = round(model_score, 4) if model_score is not None else 0.0
        if model_score is None:
            hit["final_score"] = round(hit["score"] * 0.7 + rule * 0.3, 4)
        else:
            # 模型判断相关度是主信号，字面/向量相似度作保底，避免把明显命中的排到后面
            hit["final_score"] = round(model_score * 0.6 + hit["score"] * 0.4, 4)
    hits.sort(key=lambda item: item["final_score"], reverse=True)
    for rank, hit in enumerate(hits, start=1):
        hit["rank"] = rank
        session.add(
            RerankResult(
                id=new_id("rrk"),
                tenant_id=ctx.tenant_id,
                search_id=search_id,
                chunk_id=hit["chunk_id"],
                rule_score=hit["rule_score"],
                similarity_score=hit["score"],
                model_score=hit["model_score"],
                final_score=hit["final_score"],
                rank=rank,
                rerank_mode=used_mode,
            )
        )
    session.flush()
    meta["mode"] = used_mode
    return hits, meta


def _decide(session: Session, ctx, query: str, hits: list[dict], strategy: dict, session_id: str,
            coverage: float | None = None, similarity: float | None = None) -> dict:
    threshold = float(strategy.get("min_score", 0.0))
    top = max((hit["final_score"] if "final_score" in hit else hit["score"] for hit in hits), default=0.0)
    enabled = bool(strategy.get("refusal_enabled", False))
    min_coverage = float(strategy.get("min_coverage", 0.0))
    # 换个说法问同一件事时词面覆盖率低，但绝对余弦可能偏高。前者直接放行，
    # 后者只放行到「由生成阶段按原文核验」，不把余弦边界当成事实证据。
    semantic_hit, needs_verification = _semantic_evidence(
        similarity, coverage, min_coverage
    )
    verification_required = bool(enabled and needs_verification)
    low_coverage = (
        enabled and min_coverage > 0 and coverage is not None
        and coverage < min_coverage and not semantic_hit
    )
    if not hits:
        decision, reason = "refuse", "知识库里没有命中任何分块"
    elif enabled and top < threshold:
        decision, reason = "refuse", f"最高相关度 {top:.2f} 低于阈值 {threshold:.2f}"
    elif low_coverage:
        decision, reason = "refuse", (
            f"问题里的关键词只有 {coverage:.2f} 出现在资料中（下限 {min_coverage:.2f}），"
            f"语义相似度 {similarity:.2f} 也不足，知识库没有讲这件事"
            if similarity is not None else
            f"问题里的关键词只有 {coverage:.2f} 出现在资料中（下限 {min_coverage:.2f}），知识库没有讲这件事"
        )
    else:
        decision, reason = "answer", f"最高相关度 {top:.2f} 达到阈值 {threshold:.2f}" if enabled else "未启用拒答阈值"
        if verification_required and coverage is not None:
            reason = (
                f"词面覆盖 {coverage:.2f} 低于 {min_coverage:.2f}，绝对相似度 {similarity:.2f} "
                "落在边界或强语义带：交由生成阶段依据引用原文核验"
            )
    if decision == "refuse" or enabled:
        session.add(
            AnswerDecision(
                id=new_id("ans"),
                tenant_id=ctx.tenant_id,
                session_id=session_id,
                query=query[:2000],
                decision=decision,
                reason=reason,
                top_score=round(float(top), 4),
                threshold=threshold,
            )
        )
        session.flush()
        if decision == "refuse":
            _audit(session, "rag.refusal", query[:120], {
                "reason": reason,
                "top_score": round(float(top), 4),
                "coverage": None if coverage is None else round(float(coverage), 4),
                "min_coverage": min_coverage,
            })
    return {
        "outcome": decision,
        "reason": reason,
        "top_score": round(float(top), 4),
        "threshold": threshold,
        "coverage": None if coverage is None else round(float(coverage), 4),
        "min_coverage": min_coverage,
        "similarity": None if similarity is None else round(float(similarity), 4),
        "semantic_floor": SEMANTIC_FLOOR,
        "semantic_borderline_floor": SEMANTIC_BORDERLINE_FLOOR,
        "verification_required": verification_required,
        "message": "知识库中没有足够依据回答这个问题，可以补充资料或转人工确认。" if decision == "refuse" else "",
    }


def search(
    session: Session,
    query: str,
    *,
    top_k: int | None = None,
    strategy_id: str | None = None,
    session_id: str = "",
    with_rerank: bool | None = None,
    rerank_mode: str = "",
) -> dict:
    """双路召回 + 加权融合 + 重排 + 拒答决策。保留既有 channel/reason 语义。"""

    require_role(session, "member")
    ctx = require(session)
    value = str(query or "").strip()
    if not value:
        raise ValidationError("query 不能为空")
    strategy = _resolve_strategy(session, strategy_id)
    limit = int(top_k or strategy.get("top_k") or 5)
    limit = max(1, min(limit, 20))

    rows = _candidates(session, ctx.tenant_id, ctx.user_id)
    if not rows:
        decision = {
            "outcome": "refuse",
            "reason": "本租户还没有可检索的分块",
            "top_score": 0.0,
            "threshold": float(strategy.get("min_score", 0)),
            "message": "知识库中还没有可检索的资料。",
        }
        return {
            "channel": "empty",
            "engine": "none",
            "reason": "本租户还没有可检索的分块",
            "hits": [],
            "top_k": limit,
            "strategy": strategy,
            "decision": decision,
        }

    keyword = _keyword_scores(value, rows)
    # 拒答用的两个绝对信号（融合分是查询内归一化的相对分，不能用来判拒答）：
    # 词面覆盖率，以及不归一化的余弦相似度。
    coverage = _coverage_scores(value, rows)
    vector, vector_reason, vector_engine = _vector_scores(value, rows, session)
    if keyword and vector:
        channel, engine = "hybrid", f"keyword+{vector_engine}"
    elif vector:
        channel, engine = "semantic", vector_engine
    elif keyword:
        channel, engine = "keyword", "keyword"
    else:
        channel, engine = "empty", "none"
    reason = "" if channel != "keyword" else (vector_reason or "关键词检索")

    documents = {document.id: document for _, document in rows}
    denied = _acl_denied(session, ctx, documents)
    fused = fuse(
        keyword,
        vector,
        keyword_weight=float(strategy.get("keyword_weight", 0.5)),
        vector_weight=float(strategy.get("vector_weight", 0.5)),
        limit=limit * 2,
    )
    by_chunk = {chunk.id: (chunk, document) for chunk, document in rows}
    hits: list[dict] = []
    for chunk_id, score, matched_by in fused:
        chunk, document = by_chunk[chunk_id]
        if document.id in denied:
            continue
        hits.append(_hit_row(chunk, document, score, matched_by))
        if len(hits) >= limit:
            break

    rerank_enabled = strategy.get("rerank_enabled", False) if with_rerank is None else bool(with_rerank)
    search_id = new_id("srch")
    rerank_meta: dict = {"mode": "off", "applied": False, "reason": ""}
    if rerank_enabled and hits:
        hits, rerank_meta = _rerank(
            session, ctx, search_id, hits, documents, value, mode=rerank_mode
        )
    top_coverage = (max((coverage.get(hit["chunk_id"], 0.0) for hit in hits), default=0.0)
                    if hits else None)
    top_similarity = (max((vector.get(hit["chunk_id"], 0.0) for hit in hits), default=None)
                      if (hits and vector) else None)
    decision = _decide(session, ctx, value, hits, strategy, session_id,
                       coverage=top_coverage, similarity=top_similarity)
    return {
        "channel": channel,
        "engine": engine,
        "reason": reason,
        "hits": hits,
        "top_k": limit,
        "search_id": search_id,
        "strategy": strategy,
        "fusion": {
            "keyword_candidates": len(keyword),
            "vector_candidates": len(vector),
            "keyword_weight": float(strategy.get("keyword_weight", 0.5)),
            "vector_weight": float(strategy.get("vector_weight", 0.5)),
            "rerank": (
                "model+similarity" if rerank_meta.get("mode") == "model" else "rule+similarity"
            ) if rerank_enabled and hits else "off",
            "rerank_meta": rerank_meta,
            "vector_note": vector_reason,
        },
        "decision": decision,
        "acl_denied": sorted(denied),
    }


def rerank_preview(
    session: Session,
    query: str,
    *,
    top_k: int = 5,
    strategy_id: str | None = None,
    mode: str = "",
) -> dict:
    result = search(
        session, query, top_k=top_k, strategy_id=strategy_id, with_rerank=True, rerank_mode=mode
    )
    return {
        "query": query,
        "channel": result["channel"],
        "hits": result["hits"],
        "decision": result["decision"],
        # rerank 与 rerank_meta 在 fusion 子对象里：早期版本把它们放顶层时取错过，
        # 结果预览永远显示 off，看起来像「重排没生效」。
        "mode": result.get("fusion", {}).get("rerank", "off"),
        "rerank_meta": result.get("fusion", {}).get("rerank_meta", {}),
        "note": (
            "规则模式：规则分 = 标签命中 0.7 + 30 天内更新 0.3，最终分 = 相似度 0.7 + 规则分 0.3；"
            "模型模式：最终分 = 模型相关度 0.6 + 相似度 0.4"
        ),
    }


# ---------------------------------------------------------------- 上下文组装
def assemble_context(
    session: Session, hits: list[dict], *, token_budget: int = 2000, session_id: str = ""
) -> dict:
    """把命中拼成给模型看的事实材料。

    这里必须用**完整分块正文**，不能用 `snippet`：snippet 是为界面展示截断的
    （320 字符），而分块最长 700 字符——条款的结论常落在被截掉的后半段。
    用截断片段喂模型，会让它明明检索到了却回答「资料里没有」，把检索问题
    伪装成模型能力问题。正文按 chunk_id 从库里取，避免让检索响应变胖。
    """

    require_role(session, "member")
    ctx = require(session)
    token_budget = max(120, min(int(token_budget), 8000))
    bodies: dict[str, str] = {}
    ids = [hit["chunk_id"] for hit in hits if hit.get("chunk_id")]
    if ids:
        rows = session.execute(
            select(Chunk.id, Chunk.text).where(
                Chunk.id.in_(ids), Chunk.tenant_id == ctx.tenant_id
            )
        ).all()
        bodies = {row[0]: row[1] for row in rows}
    seen: set[str] = set()
    picked: list[dict] = []
    used = 0
    dropped: list[str] = []
    texts: dict[str, str] = {}
    for hit in sorted(hits, key=lambda item: item.get("final_score", item.get("score", 0)), reverse=True):
        if hit["document_id"] in seen:
            dropped.append(hit["chunk_id"])
            continue
        body = bodies.get(hit["chunk_id"]) or hit.get("text") or hit.get("snippet", "")
        cost = max(1, int(len(body) / 2.2))
        if used + cost > token_budget:
            dropped.append(hit["chunk_id"])
            continue
        used += cost
        seen.add(hit["document_id"])
        picked.append(hit)
        texts[hit["chunk_id"]] = body
    lines = [
        f"[{index}] {hit['citation']}\n{texts.get(hit['chunk_id'], hit.get('snippet', ''))}"
        for index, hit in enumerate(picked, start=1)
    ]
    row = ContextBundle(
        id=new_id("ctx"),
        tenant_id=ctx.tenant_id,
        session_id=session_id[:64],
        token_budget=token_budget,
        used_tokens=used,
        chunk_ids=json.dumps([hit["chunk_id"] for hit in picked]),
        strategy="dedupe-by-document+trim",
        created_by=ctx.user_id or "",
    )
    session.add(row)
    session.flush()
    _audit(
        session,
        "rag.context.assemble",
        session_id or "ad-hoc",
        {"bundle_id": row.id, "picked": len(picked), "used_tokens": used, "budget": token_budget},
    )
    return {
        "bundle_id": row.id,
        "text": "\n\n".join(lines),
        "used_tokens": used,
        "token_budget": token_budget,
        "chunk_ids": [hit["chunk_id"] for hit in picked],
        "dropped": dropped,
        "sources": [{"title": hit["title"], "citation": hit["citation"], "deep_link": hit.get("deep_link", "")} for hit in picked],
    }


def answer(
    session: Session, query: str, *, top_k: int = 5, strategy_id: str | None = None, session_id: str = ""
) -> dict:
    result = search(session, query, top_k=top_k, strategy_id=strategy_id, session_id=session_id)
    decision = result["decision"]
    if decision["outcome"] == "refuse":
        return {
            "grounded": False,
            "answer": decision["message"],
            "reason": decision["reason"],
            "hits": result["hits"],
            "context": None,
            "decision": decision,
            "channel": result["channel"],
        }
    # 问答场景给足预算：5 个完整分块约 1600 tokens，1200 会把最后一两块挤掉。
    context = assemble_context(session, result["hits"], token_budget=2000, session_id=session_id)
    return {
        "grounded": True,
        "answer": None,
        "reason": decision["reason"],
        "hits": result["hits"],
        "context": context,
        "decision": decision,
        "channel": result["channel"],
    }


# ---------------------------------------------------------------- 引用定位
def locate(
    session: Session, document_id: str, *, chunk_id: str = "", message_id: str = ""
) -> dict:
    require_role(session, "member")
    ctx = require(session)
    document = session.scalars(
        select(Document).where(
            Document.id == str(document_id), Document.tenant_id == ctx.tenant_id, _visible(ctx.user_id)
        )
    ).first()
    if not document:
        raise NotFound("文档不存在")
    chunks = list(
        session.scalars(select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal))
    )
    if not chunks:
        raise NotFound("该文档没有分块")
    target = next((chunk for chunk in chunks if chunk.id == chunk_id), chunks[0])
    index = chunks.index(target)
    neighbours = chunks[max(0, index - 1) : index + 2]
    deep_link = (
        f"/#/knowledge?doc={document.id}&chunk={target.id}"
        f"&page={target.page or ''}&paragraph={target.paragraph or ''}"
    )
    row = CitationLink(
        id=new_id("cit"),
        tenant_id=ctx.tenant_id,
        message_id=str(message_id or "")[:64],
        document_id=document.id,
        chunk_id=target.id,
        page_from=target.page,
        page_to=target.page_end,
        paragraph_from=target.paragraph,
        paragraph_to=target.paragraph_end,
        deep_link=deep_link,
        created_by=ctx.user_id or "",
    )
    session.add(row)
    session.flush()
    _audit(
        session,
        "rag.citation.open",
        document.title,
        {"document_id": document.id, "chunk_id": target.id, "message_id": row.message_id},
    )
    return {
        "document": {"id": document.id, "title": document.title, "source_type": document.source_type},
        "chunk": {
            "id": target.id,
            "ordinal": target.ordinal,
            "page": target.page,
            "page_end": target.page_end,
            "paragraph": target.paragraph,
            "paragraph_end": target.paragraph_end,
            "text": target.text,
        },
        "context": [{"id": chunk.id, "text": chunk.text} for chunk in neighbours],
        "deep_link": deep_link,
        "citation_link_id": row.id,
    }


# ---------------------------------------------------------------- 文档 ACL
def set_document_acl(
    session: Session,
    document_id: str,
    rules: list[dict],
) -> list[dict]:
    require_role(session, "admin")
    ctx = require(session)
    document = session.scalars(
        select(Document).where(Document.id == str(document_id), Document.tenant_id == ctx.tenant_id)
    ).first()
    if not document:
        raise NotFound("文档不存在")
    existing = {
        (row.subject_type, row.subject): row
        for row in session.scalars(
            select(DocAcl).where(DocAcl.tenant_id == ctx.tenant_id, DocAcl.document_id == document.id)
        )
    }
    kept: set[tuple[str, str]] = set()
    for raw in rules or []:
        subject_type = str(raw.get("subject_type") or "role").strip().lower()
        if subject_type not in {"role", "department", "user"}:
            raise ValidationError("subject_type 只能是 role/department/user")
        subject = str(raw.get("subject") or "").strip()[:80]
        if not subject:
            raise ValidationError("subject 不能为空")
        permission = str(raw.get("permission") or "read").strip().lower()
        if permission not in {"read", "write"}:
            raise ValidationError("permission 只能是 read/write")
        classification_min = _classification(raw.get("classification_min") or "internal")
        key = (subject_type, subject)
        kept.add(key)
        row = existing.get(key)
        if row is None:
            session.add(
                DocAcl(
                    id=new_id("acl"),
                    tenant_id=ctx.tenant_id,
                    document_id=document.id,
                    subject_type=subject_type,
                    subject=subject,
                    permission=permission,
                    classification_min=classification_min,
                )
            )
        else:
            row.permission = permission
            row.classification_min = classification_min
    for key, row in existing.items():
        if key not in kept:
            session.delete(row)
    session.flush()
    _audit(
        session,
        "doc.acl.update",
        document.title,
        {"document_id": document.id, "rules": [{"subject_type": t, "subject": s} for t, s in sorted(kept)]},
    )
    return list_document_acl(session, document.id)


def list_document_acl(session: Session, document_id: str) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(DocAcl).where(DocAcl.tenant_id == ctx.tenant_id, DocAcl.document_id == str(document_id))
    )
    return [
        {
            "subject_type": row.subject_type,
            "subject": row.subject,
            "permission": row.permission,
            "classification_min": row.classification_min,
        }
        for row in rows
    ]


# ---------------------------------------------------------------- 知识图谱
def upsert_entity(
    session: Session, *, name: str, type: str = "concept", props: dict | None = None, document_id: str = ""
) -> KgEntity:
    require_role(session, "member")
    ctx = require(session)
    title = _text(name, "实体名称", 160)
    row = session.scalars(
        select(KgEntity).where(
            KgEntity.tenant_id == ctx.tenant_id, KgEntity.name == title, KgEntity.type == str(type or "concept")[:40]
        )
    ).first()
    if row is None:
        row = KgEntity(
            id=new_id("kge"),
            tenant_id=ctx.tenant_id,
            name=title,
            type=str(type or "concept")[:40],
            props=json.dumps(props or {}, ensure_ascii=False),
            document_id=str(document_id or "")[:64],
        )
        session.add(row)
    elif props:
        row.props = json.dumps(props, ensure_ascii=False)
    session.flush()
    _audit(session, "kg.entity.upsert", title, {"entity_id": row.id, "type": row.type, "document_id": row.document_id})
    return row


def upsert_relation(
    session: Session, *, from_id: str, to_id: str, relation: str = "co_occurs", weight: float = 1.0
) -> KgRelation:
    require_role(session, "member")
    ctx = require(session)
    if from_id == to_id:
        raise ValidationError("关系两端不能是同一实体")
    for entity_id in (from_id, to_id):
        exists = session.scalars(
            select(KgEntity).where(KgEntity.id == str(entity_id), KgEntity.tenant_id == ctx.tenant_id)
        ).first()
        if not exists:
            raise NotFound(f"实体 {entity_id} 不存在")
    row = KgRelation(
        id=new_id("kgr"),
        tenant_id=ctx.tenant_id,
        from_id=str(from_id),
        to_id=str(to_id),
        relation=str(relation or "co_occurs")[:60],
        weight=float(weight),
    )
    session.add(row)
    session.flush()
    return row


def graph(session: Session, *, entity_id: str = "", limit: int = 200) -> dict:
    require_role(session, "member")
    ctx = require(session)
    limit = max(1, min(int(limit), 500))
    entities = list(
        session.scalars(select(KgEntity).where(KgEntity.tenant_id == ctx.tenant_id).limit(limit))
    )
    ids = {row.id for row in entities}
    relations = [
        row
        for row in session.scalars(select(KgRelation).where(KgRelation.tenant_id == ctx.tenant_id))
        if row.from_id in ids and row.to_id in ids
    ]
    if entity_id:
        keep = {entity_id}
        for row in relations:
            if entity_id in (row.from_id, row.to_id):
                keep.update({row.from_id, row.to_id})
        entities = [row for row in entities if row.id in keep]
        ids = {row.id for row in entities}
        relations = [row for row in relations if row.from_id in ids and row.to_id in ids]
    return {
        "nodes": [
            {"id": row.id, "name": row.name, "type": row.type, "props": json.loads(row.props or "{}")}
            for row in entities
        ],
        "edges": [
            {"from": row.from_id, "to": row.to_id, "relation": row.relation, "weight": row.weight}
            for row in relations
        ],
        "note": "关系来源为规则抽取（同一文档内标签共现）或人工标注",
    }


def extract_graph(session: Session, *, base_id: str = "", limit_docs: int = 50) -> dict:
    """规则抽取：文档标题、标签作为实体，文档-标签连边，同文档标签两两共现。"""

    require_role(session, "admin")
    ctx = require(session)
    documents = _documents_in_scope(session, ctx.tenant_id, base_id, "")[: max(1, min(limit_docs, 200))]
    entity_count = 0
    relation_count = 0
    for document in documents:
        doc_entity = upsert_entity(session, name=document.title, type="document", document_id=document.id)
        entity_count += 1
        tags = [
            row.tag
            for row in session.scalars(
                select(DocTag).where(DocTag.tenant_id == ctx.tenant_id, DocTag.document_id == document.id)
            )
        ]
        tag_entities = []
        for tag in tags:
            entity = upsert_entity(session, name=tag, type="tag", document_id=document.id)
            entity_count += 1
            tag_entities.append(entity)
            upsert_relation(session, from_id=doc_entity.id, to_id=entity.id, relation="tagged")
            relation_count += 1
        for index, left in enumerate(tag_entities):
            for right in tag_entities[index + 1 :]:
                upsert_relation(session, from_id=left.id, to_id=right.id, relation="co_occurs", weight=1.0)
                relation_count += 1
    return {
        "documents": len(documents),
        "entities": entity_count,
        "relations": relation_count,
        "mode": "rule-based (title/tag + co-occurrence)",
        "note": "未接真实抽取模型；关系为同文档标签共现，可人工修订",
    }


# ---------------------------------------------------------------- 评测
NEGATIVE_TEMPLATES = (
    "本租户之外的行业监管编号 {token} 对应哪条规定？",
    "编号 {token} 的供应商结算折扣是多少？",
    "2029 年 {token} 项目的预算上限是多少？",
    "海外分公司 {token} 的用印流程由谁审批？",
)

# 同一分块可生成多类问题：分块数少于题量时按模板轮转，保证评测集题量达标。
POSITIVE_TEMPLATES = (
    "《{title}》中关于「{stem}」的内容是什么？",
    "《{title}》里「{stem}」这条要求怎么规定的？",
    "按照《{title}》，「{stem}」需要满足哪些条件？",
    "《{title}》对「{stem}」有哪些说明？",
    "在《{title}》中查找与「{stem}」相关的条款。",
)


def create_eval_set(
    session: Session, *, name: str, count: int = 100, negatives: int = 20, base_id: str = ""
) -> EvalSet:
    require_role(session, "admin")
    ctx = require(session)
    title = _text(name, "评测集名称", 160)
    count = max(1, min(int(count), 500))
    negatives = max(0, min(int(negatives), 100))
    documents = _documents_in_scope(session, ctx.tenant_id, base_id, "")
    doc_ids = {document.id for document in documents}
    chunks = [
        chunk
        for chunk in session.scalars(select(Chunk).where(Chunk.tenant_id == ctx.tenant_id).order_by(Chunk.document_id, Chunk.ordinal))
        if chunk.document_id in doc_ids
    ]
    if not chunks:
        raise ValidationError("没有可用的分块，请先入库文档")
    step = max(1, len(chunks) // count)
    picked = chunks[::step][:count] or chunks[:count]
    titles = {document.id: document.title for document in documents}
    row = EvalSet(
        id=new_id("evs"),
        tenant_id=ctx.tenant_id,
        name=title,
        question_count=0,
        source="synthetic",
        created_by=ctx.user_id or "",
    )
    session.add(row)
    session.flush()
    total = 0
    for index in range(count):
        chunk = picked[index % len(picked)]
        stem = re.sub(r"\s+", " ", chunk.text).strip()[:28]
        template = POSITIVE_TEMPLATES[index % len(POSITIVE_TEMPLATES)]
        session.add(
            EvalItem(
                id=new_id("evi"),
                tenant_id=ctx.tenant_id,
                set_id=row.id,
                question=template.format(title=titles.get(chunk.document_id, "文档"), stem=stem),
                expected_answer=chunk.text[:200],
                expected_doc_ids=json.dumps([chunk.document_id]),
                kind="positive",
            )
        )
        total += 1
    for index in range(negatives):
        session.add(
            EvalItem(
                id=new_id("evi"),
                tenant_id=ctx.tenant_id,
                set_id=row.id,
                question=NEGATIVE_TEMPLATES[index % len(NEGATIVE_TEMPLATES)].format(token=f"N{1000 + index}"),
                expected_answer="",
                expected_doc_ids="[]",
                kind="negative",
            )
        )
        total += 1
    row.question_count = total
    session.flush()
    _audit(session, "rag.eval.create", title, {"set_id": row.id, "questions": total, "negatives": negatives})
    return row


def eval_set_row(row: EvalSet) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "question_count": row.question_count,
        "source": row.source,
        "created_at": row.created_at.isoformat(),
    }


def list_eval_sets(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(EvalSet).where(EvalSet.tenant_id == ctx.tenant_id).order_by(EvalSet.created_at.desc())
    )
    return [eval_set_row(row) for row in rows]


def run_eval(session: Session, set_id: str, *, strategy_id: str | None = None) -> dict:
    require_role(session, "admin")
    ctx = require(session)
    row = session.scalars(
        select(EvalSet).where(EvalSet.id == str(set_id), EvalSet.tenant_id == ctx.tenant_id)
    ).first()
    if not row:
        raise NotFound("评测集不存在")
    items = list(
        session.scalars(select(EvalItem).where(EvalItem.tenant_id == ctx.tenant_id, EvalItem.set_id == row.id))
    )
    if not items:
        raise ValidationError("评测集没有题目")
    positives = [item for item in items if item.kind == "positive"]
    negatives = [item for item in items if item.kind == "negative"]
    recall_hits = 0
    citation_hit = 0
    citation_total = 0
    refusal_hits = 0
    details = []
    for item in items:
        expected = set(json.loads(item.expected_doc_ids or "[]"))
        result = search(session, item.question, top_k=5, strategy_id=strategy_id, with_rerank=True)
        top_docs = [hit["document_id"] for hit in result["hits"][:5]]
        refused = result["decision"]["outcome"] == "refuse"
        if item.kind == "positive":
            hit = bool(expected & set(top_docs))
            recall_hits += 1 if hit else 0
            citation_total += len(top_docs)
            citation_hit += sum(1 for doc in top_docs if doc in expected)
            details.append({"question": item.question, "kind": "positive", "hit": hit, "top": top_docs[:3]})
        else:
            refusal_hits += 1 if refused else 0
            details.append({"question": item.question, "kind": "negative", "refused": refused})
    recall5 = round(recall_hits / max(1, len(positives)), 4)
    citation_precision = round(citation_hit / max(1, citation_total), 4)
    refusal_accuracy = round(refusal_hits / max(1, len(negatives)), 4)
    run = EvalRun(
        id=new_id("evr"),
        tenant_id=ctx.tenant_id,
        set_id=row.id,
        strategy_id=str(strategy_id or "")[:64],
        recall5=recall5,
        citation_precision=citation_precision,
        refusal_accuracy=refusal_accuracy,
        details=json.dumps(details[:500], ensure_ascii=False),
        status="completed",
        created_by=ctx.user_id or "",
    )
    session.add(run)
    session.flush()
    _audit(
        session,
        "rag.eval.run",
        row.name,
        {
            "set_id": row.id,
            "run_id": run.id,
            "questions": len(items),
            "recall5": recall5,
            "citation_precision": citation_precision,
            "refusal_accuracy": refusal_accuracy,
            "source": row.source,
        },
    )
    return {
        "run_id": run.id,
        "set_id": row.id,
        "questions": len(items),
        "positives": len(positives),
        "negatives": len(negatives),
        "recall5": recall5,
        "citation_precision": citation_precision,
        "refusal_accuracy": refusal_accuracy,
        "source": row.source,
        "note": "合成评测集，用于回归对比，不是客户金标准；指标由本地确定性检索算出",
    }


def list_eval_runs(session: Session, set_id: str = "") -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    stmt = select(EvalRun).where(EvalRun.tenant_id == ctx.tenant_id)
    if set_id:
        stmt = stmt.where(EvalRun.set_id == str(set_id))
    rows = session.scalars(stmt.order_by(EvalRun.created_at.desc()).limit(20))
    return [
        {
            "id": row.id,
            "set_id": row.set_id,
            "strategy_id": row.strategy_id,
            "recall5": row.recall5,
            "citation_precision": row.citation_precision,
            "refusal_accuracy": row.refusal_accuracy,
            "status": row.status,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
