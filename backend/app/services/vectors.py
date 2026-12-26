"""分块向量落库（PostgreSQL + pgvector）。

`chunks.embedding` 存的是 JSON 文本，供进程内余弦兜底；pgvector 的
`chunk_vectors` 是另一张带维度约束的表，必须显式写入。少了这一步，
近邻检索永远查空表——功能看起来实现了，实际不生效，而且不会报错。
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.knowledge import Chunk

logger = logging.getLogger("ruopu.vectors")

_warned: set[str] = set()


def _warn_once(key: str, message: str, *args: object) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def reset_warnings() -> None:
    """测试用：允许同一进程内重新观察警告。"""

    _warned.clear()


def warn_pgvector_failure(exc: BaseException) -> None:
    """pgvector 检索失败时记录一次可定位的原因，不再静默回退。"""

    _warn_once(
        "search",
        "pgvector 检索失败（%s: %s），改用进程内余弦兜底",
        exc.__class__.__name__,
        str(exc)[:200],
    )


def sync_document_vectors(session: Session, document_id: str) -> int:
    """把某文档的分块向量同步进 `chunk_vectors`，返回写入条数。

    非 PostgreSQL、扩展未部署、维度不符时返回 0 并记录一次警告——
    不抛错：向量索引是可选的加速层，不该让入库失败；但必须留下痕迹，
    否则「检索为什么没走 pgvector」永远查不出来。
    """

    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return 0

    rows = list(
        session.execute(
            select(Chunk.id, Chunk.tenant_id, Chunk.embedding).where(
                Chunk.document_id == document_id
            )
        ).all()
    )
    if not rows:
        return 0

    expected = get_settings().embedding_dim
    payload: list[dict[str, str]] = []
    for row in rows:
        if not row.embedding:
            continue
        try:
            vector = json.loads(row.embedding)
        except json.JSONDecodeError:
            continue
        if len(vector) != expected:
            _warn_once(
                "dim",
                "向量维度 %s 与 chunk_vectors 定义 %s 不一致，跳过写入；"
                "请把 EMBEDDING_DIM 调成模型实际维度后重建索引",
                len(vector),
                expected,
            )
            return 0
        literal = "[" + ",".join(f"{float(value):.6f}" for value in vector) + "]"
        payload.append({"chunk_id": row.id, "tenant_id": row.tenant_id, "embedding": literal})

    if not payload:
        return 0

    try:
        session.execute(
            text("DELETE FROM chunk_vectors WHERE chunk_id = ANY(:ids)"),
            {"ids": [item["chunk_id"] for item in payload]},
        )
        session.execute(
            text(
                "INSERT INTO chunk_vectors (chunk_id, tenant_id, embedding) "
                "VALUES (:chunk_id, :tenant_id, CAST(:embedding AS vector)) "
                "ON CONFLICT (chunk_id) DO UPDATE "
                "SET tenant_id = EXCLUDED.tenant_id, embedding = EXCLUDED.embedding"
            ),
            payload,
        )
    except Exception as exc:  # noqa: BLE001 - 向量表缺失时不应阻断入库
        _warn_once(
            "write",
            "写入 chunk_vectors 失败（%s: %s），本次检索走进程内余弦兜底",
            exc.__class__.__name__,
            str(exc)[:200],
        )
        return 0
    return len(payload)


def write_vectors(session: Session, items: list[tuple[str, str, list[float]]]) -> int:
    """把一批 (chunk_id, tenant_id, vector) 直接写进 pgvector 表。

    后台索引是分批推进的，不能每批都把整篇文档重扫一遍（那是 O(n²)），
    所以单独提供按批写入的入口。非 PostgreSQL 静默跳过，与同步路径口径一致。
    """

    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql" or not items:
        return 0

    expected = get_settings().embedding_dim
    payload: list[dict[str, str]] = []
    for chunk_id, tenant_id, vector in items:
        if len(vector) != expected:
            _warn_once(
                "dim",
                "向量维度 %s 与 chunk_vectors 定义 %s 不一致，跳过写入；"
                "请把 EMBEDDING_DIM 调成模型实际维度后重建索引",
                len(vector),
                expected,
            )
            return 0
        literal = "[" + ",".join(f"{float(value):.6f}" for value in vector) + "]"
        payload.append({"chunk_id": chunk_id, "tenant_id": tenant_id, "embedding": literal})

    try:
        session.execute(
            text(
                "INSERT INTO chunk_vectors (chunk_id, tenant_id, embedding) "
                "VALUES (:chunk_id, :tenant_id, CAST(:embedding AS vector)) "
                "ON CONFLICT (chunk_id) DO UPDATE "
                "SET tenant_id = EXCLUDED.tenant_id, embedding = EXCLUDED.embedding"
            ),
            payload,
        )
    except Exception as exc:  # noqa: BLE001 - 向量表缺失时不应阻断索引
        _warn_once("write", "写入 chunk_vectors 失败（%s: %s），本次检索走进程内余弦兜底", exc.__class__.__name__, str(exc)[:200])
        return 0
    return len(payload)


def existing_chunk_ids(session: Session, chunk_ids: list[str]) -> set[str]:
    """已经写进 pgvector 的分块 id。

    后台索引续跑时用它跳过算过的块：一篇 8MB 文档跑一次要几分钟，
    进程重启/上游抖一下就从第一块重算，等于永远追不上进度。
    """

    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql" or not chunk_ids:
        return set()
    try:
        rows = session.execute(
            text("SELECT chunk_id FROM chunk_vectors WHERE chunk_id IN :ids").bindparams(
                bindparam("ids", expanding=True)
            ),
            {"ids": chunk_ids},
        ).all()
    except Exception as exc:  # noqa: BLE001 - 向量表缺失时按全量重算，不影响正确性
        _warn_once(
            "resume",
            "读取 chunk_vectors 失败（%s: %s），本次按全量重算",
            exc.__class__.__name__,
            str(exc)[:200],
        )
        return set()
    return {str(row[0]) for row in rows}
