"""大文档的后台索引。

为什么需要：上游嵌入接口单批上限 10 条、约 0.9 秒一批，也就是 ~11 块/秒。
8MB 文本能切出 5000+ 块 → 光嵌入就要八分钟以上。同步上传必然先撞上网关
300 秒读超时，用户看到的是 504，而文档其实还在后台慢慢算——既没提示也
没法重试，最后还可能留下一条重复文档。

所以把「重活」从请求里摘出来：
  1. 上传请求只做解析、分块、落库（毫秒级），状态置 indexing，返回 202；
  2. 后台线程分批嵌入，每批提交一次，进度可续；
  3. 全部完成后 status=ready、embedding_channel=semantic；
     失败则保持 ready + keyword，并把原因写进 error 字段（不假装成功）。

单实例私有化部署下这就是"够用的队列"。多副本时同一文档可能被两个进程同时
索引——写入是按 chunk_id 的 upsert，重复执行结果一致，只会多花算力。
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import db
from app.core.tenant_context import TenantContext, bound, require
from app.models.knowledge import Chunk, Document
from app.services import embeddings
from app.services import vectors as vector_store

logger = logging.getLogger("ruopu.indexing")

# 单 worker：索引是 CPU/网络混合的重活，并发多篇反而互相拖慢，
# 也让上游更容易限流。排队等待比一起变慢更好预测。
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ruopu-index")

WINDOW = 100  # 每批处理的块数：够大以摊薄事务开销，够小以保住进度


def submit(document_id: str, tenant_id: str, user_id: str) -> None:
    _executor.submit(_run, document_id, tenant_id, user_id)


def _run(document_id: str, tenant_id: str, user_id: str) -> None:
    try:
        with db.session_scope() as session:
            with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
                index_document(session, document_id)
                session.commit()
    except Exception as exc:  # noqa: BLE001 - 后台任务不能把异常吞成静默悬挂
        logger.exception("后台索引失败 doc=%s: %s", document_id, exc)
        # 预期内的嵌入失败在 index_document 里已经收敛；走到这里的是意外异常
        # （数据库断连、代码缺陷等）。不能让文档永远停在 indexing，否则用户
        # 既看不到原因，也不会在手动补齐时被重新排队。
        try:
            with db.session_scope() as session:
                with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
                    document = session.scalars(
                        select(Document).where(
                            Document.id == document_id,
                            Document.tenant_id == tenant_id,
                        )
                    ).first()
                    if document is not None and document.status == "indexing":
                        document.status = "ready"
                        document.embedding_channel = "keyword"
                        document.error = (
                            f"后台索引异常（{exc.__class__.__name__}: {str(exc)[:120]}），"
                            "可重试补齐索引"
                        )[:400]
                        session.commit()
        except Exception:  # noqa: BLE001
            logger.exception("记录后台索引失败状态时再次出错 doc=%s", document_id)


def index_document(session: Session, document_id: str) -> str:
    """给一篇 indexing 文档补齐向量，返回最终状态。"""

    # 只按 id 取会把「别家的文档」也读出来（RLS 之外的兜底），
    # 所以显式带上当前租户；后台任务始终在 bound() 里跑。
    context = require(session)
    document = session.scalars(
        select(Document).where(Document.id == document_id, Document.tenant_id == context.tenant_id)
    ).first()
    if document is None or document.status not in {"indexing"}:
        return document.status if document else "missing"

    rows = list(
        session.execute(
            select(Chunk.id, Chunk.ordinal, Chunk.text)
            .where(Chunk.document_id == document_id, Chunk.tenant_id == context.tenant_id)
            .order_by(Chunk.ordinal)
        ).all()
    )
    if not rows:
        document.status = "ready"
        document.embedding_channel = "keyword"
        return document.status

    # 读完就结束事务：下面每批嵌入要几秒到几十秒，拿着事务空转会被
    # idle_in_transaction_session_timeout（60 秒）掐断连接，写回时直接
    # PendingRollbackError —— 这正是同步入库踩过的坑，后台任务不能重犯。
    session.commit()

    total = len(rows)
    # 续跑：已经写进 chunk_vectors 的块不再重算。后台索引一篇 8MB 文档要几分钟，
    # 进程重启或上游抖一下就从第一块重来，等于永远追不上进度。
    done = vector_store.existing_chunk_ids(session, [row.id for row in rows])
    # 上面这条 SELECT 会开启新事务；嵌入是几十秒级网络调用，不能把事务
    # 空挂着等 PG 的 idle_in_transaction_session_timeout 来掐断。
    session.commit()
    pending = [row for row in rows if row.id not in done]

    embedded = 0
    missing = 0
    reasons: list[str] = []
    for start in range(0, len(pending), WINDOW):
        window = pending[start : start + WINDOW]
        result = embeddings.embed([row.text for row in window], tolerate_partial=True)
        if result.vectors is None:
            # 整窗都失败：不再继续硬打上游（越打越慢），把已算好的落盘后停下，
            # 剩下的留给下一次续跑——进度是持久的，不是从零重来。
            missing += len(pending) - start
            reasons.append(result.reason or "嵌入失败")
            break
        by_id = {
            row.id: vector
            for row, vector in zip(window, result.vectors)
            if vector is not None
        }
        if len(by_id) < len(window):
            missing += len(window) - len(by_id)
            if result.reason:
                reasons.append(result.reason)
        if not by_id:
            continue
        chunks = list(
            session.scalars(
                select(Chunk).where(Chunk.id.in_(list(by_id)), Chunk.tenant_id == context.tenant_id)
            ).all()
        )
        for chunk in chunks:
            import json

            chunk.embedding = json.dumps(by_id[chunk.id])
        session.flush()
        vector_store.write_vectors(
            session,
            [(chunk.id, chunk.tenant_id, by_id[chunk.id]) for chunk in chunks],
        )
        session.commit()  # 每批落盘：进程中途被杀也只丢最后一批
        embedded += len(chunks)

    document.status = "ready"
    if embedded == 0 and missing:
        # 一块都没算成：整篇只能是关键词，原因必须原样带出来
        document.embedding_channel = "keyword"
        document.error = (reasons[0] if reasons else "嵌入失败")[:400]
        logger.warning("文档 %s 索引降级为关键词：%s", document_id, document.error[:160])
        return document.status

    document.embedding_channel = "semantic"
    if missing:
        # 部分完成：通道按「语义」记，但缺口必须写清楚，否则又是一次静默降级
        detail = "；".join(dict.fromkeys(reasons))[:200]
        document.error = (
            f"索引未完成：{missing}/{total} 块没有向量（{detail}）。"
            "这些块只参与关键词匹配，可重试补齐索引。"
        )[:400]
        logger.warning("文档 %s 索引部分完成 %s/%s：%s", document_id, total - missing, total, detail[:120])
    else:
        document.error = ""
    return document.status


def resume_pending() -> int:
    """启动时把中断的索引重新排队（进程崩溃、重启都会留下 indexing）。"""

    with db.session_scope() as session:
        from app.core.tenant_context import system_scope

        with system_scope(session, reason="启动时恢复未完成的知识索引"):
            rows = list(
                session.execute(
                    select(Document.id, Document.tenant_id, Document.created_by).where(
                        Document.status == "indexing"
                    )
                ).all()
            )
    for row in rows:
        submit(row.id, row.tenant_id, row.created_by)
    if rows:
        logger.info("恢复 %s 篇未完成索引的文档", len(rows))
    return len(rows)
