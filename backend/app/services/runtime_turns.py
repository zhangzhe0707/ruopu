"""回合权威状态的读写。

所有入口都显式接收 tenant_id 并写进 WHERE：心跳来自内部服务（没有用户令牌），
不能依赖会话上下文，显式传参比隐式绑定更不容易写漏。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import new_id
from app.models.runtime_turn import RuntimeTurn

TURN_STATUSES = ("pending", "running", "completed", "failed", "cancelled")
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


def now_naive() -> datetime:
    """朴素 UTC：与 usage_records 保持一致，避免 SQLite 上带时区比较恒为 0。"""

    return datetime.now(timezone.utc).replace(tzinfo=None)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=None) if value.tzinfo else value


def start(
    session: Session,
    *,
    tenant_id: str,
    session_id: str,
    user_id: str,
    claim_token: str = "",
) -> RuntimeTurn:
    """写入 pending 行。调用方须与用户消息同一次 commit，保证崩溃后仍有权威记录。"""

    row = RuntimeTurn(
        turn_id=new_id("trn"),
        tenant_id=str(tenant_id),
        session_id=str(session_id),
        user_id=str(user_id or ""),
        status="pending",
        claim_token=claim_token or secrets.token_hex(16),
    )
    session.add(row)
    session.flush()
    return row


def get(session: Session, turn_id: str, *, tenant_id: str) -> RuntimeTurn | None:
    return session.scalars(
        select(RuntimeTurn).where(
            RuntimeTurn.turn_id == str(turn_id),
            RuntimeTurn.tenant_id == str(tenant_id),
        )
    ).first()


def mark_running(session: Session, turn_id: str, *, tenant_id: str) -> RuntimeTurn | None:
    row = get(session, turn_id, tenant_id=tenant_id)
    if row is None or row.status in TERMINAL_STATUSES:
        return row
    stamp = now_naive()
    row.status = "running"
    row.started_at = _naive(row.started_at) or stamp
    row.heartbeat_at = stamp
    session.flush()
    return row


def heartbeat(session: Session, turn_id: str, *, tenant_id: str) -> RuntimeTurn | None:
    """刷新心跳。终态行返回自身但不改写，避免把已完成的回合重新拉回 running。"""

    row = get(session, turn_id, tenant_id=tenant_id)
    if row is None:
        return None
    if row.status in TERMINAL_STATUSES:
        return row
    stamp = now_naive()
    row.status = "running"
    row.started_at = _naive(row.started_at) or stamp
    row.heartbeat_at = stamp
    session.flush()
    return row


def finish(
    session: Session,
    turn_id: str,
    *,
    tenant_id: str,
    status: str,
    error: str = "",
) -> RuntimeTurn | None:
    if status not in TURN_STATUSES:
        raise ValueError(f"非法回合状态 {status}")
    row = get(session, turn_id, tenant_id=tenant_id)
    if row is None:
        return None
    stamp = now_naive()
    row.status = status
    row.started_at = _naive(row.started_at) or stamp
    row.finished_at = stamp
    row.error = str(error or "")[:600]
    session.flush()
    return row


def list_unfinished(
    session: Session,
    *,
    tenant_id: str,
    older_than_seconds: int = 0,
) -> list[RuntimeTurn]:
    """列出未终态且心跳（无心跳时用 started_at / created_at）已超时的回合。

    在 Python 侧比较时间：SQLite 与 PostgreSQL 的返回类型不同（朴素 vs 带时区），
    跨方言 SQL 比较容易在某一侧恒为假。悬挂回合数量很小，读出来比较更稳。
    """

    rows = list(
        session.scalars(
            select(RuntimeTurn).where(
                RuntimeTurn.tenant_id == str(tenant_id),
                RuntimeTurn.status.in_(("pending", "running")),
            )
        )
    )
    if older_than_seconds <= 0:
        return rows
    threshold = now_naive() - timedelta(seconds=int(older_than_seconds))
    stale: list[RuntimeTurn] = []
    for row in rows:
        reference = _naive(row.heartbeat_at) or _naive(row.started_at) or _naive(row.created_at)
        if reference is None or reference <= threshold:
            stale.append(row)
    return stale


def snapshot(row: RuntimeTurn) -> dict:
    return {
        "turn_id": row.turn_id,
        "tenant_id": row.tenant_id,
        "session_id": row.session_id,
        "user_id": row.user_id,
        "status": row.status,
        "claim_token": row.claim_token,
        "started_at": _naive(row.started_at).isoformat() if row.started_at else None,
        "heartbeat_at": _naive(row.heartbeat_at).isoformat() if row.heartbeat_at else None,
        "finished_at": _naive(row.finished_at).isoformat() if row.finished_at else None,
        "error": row.error,
    }
