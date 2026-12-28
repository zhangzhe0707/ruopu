"""用量计量与配额判定。"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.tenant_context import tenant_id
from app.models.tenant import Tenant
from app.models.usage import UsageRecord


def record(
    session: Session,
    *,
    prompt_tokens: int,
    completion_tokens: int,
    channel: str = "gateway",
    agent_key: str = "default",
    session_id: str | None = None,
    chat_session_id: str | None = None,
    user_id: str | None = None,
    provider_model: str = "",
    latency_ms: int = 0,
    status: str = "ok",
) -> UsageRecord:
    total = int(prompt_tokens) + int(completion_tokens)
    if not user_id:
        # 未显式指定时归属到当前上下文用户，保证成员额度统计不失真
        from app.core.tenant_context import current as current_context

        context = current_context(session)
        user_id = context.user_id if context else None
    row = UsageRecord(
        id=f"use_{os.urandom(8).hex()}",
        tenant_id=tenant_id(session),
        user_id=user_id,
        agent_key=agent_key or "default",
        session_id=session_id,
        chat_session_id=chat_session_id,
        channel=channel,
        provider_model=provider_model[:120],
        prompt_tokens=int(prompt_tokens),
        completion_tokens=int(completion_tokens),
        total_tokens=total,
        latency_ms=int(latency_ms),
        status=status,
    )
    session.add(row)
    session.flush()
    return row


def monthly_total(session: Session) -> int:
    current = tenant_id(session)
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
    stmt = (
        select(func.coalesce(func.sum(UsageRecord.total_tokens), 0))
        .where(UsageRecord.tenant_id == current, UsageRecord.created_at >= since)
    )
    return int(session.scalar(stmt) or 0)


def recent_requests(session: Session, seconds: int = 60) -> int:
    current = tenant_id(session)
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=seconds)
    stmt = (
        select(func.count())
        .select_from(UsageRecord)
        .where(UsageRecord.tenant_id == current, UsageRecord.created_at >= since)
    )
    return int(session.scalar(stmt) or 0)


def tenant_limits(session: Session) -> tuple[int, int]:
    current = tenant_id(session)
    tenant = session.get(Tenant, current)
    if tenant is None:
        return 0, 0
    return int(tenant.monthly_token_limit or 0), int(tenant.rpm_limit or 0)


def summary(session: Session) -> dict:
    current = tenant_id(session)
    limit, rpm = tenant_limits(session)
    rows = session.execute(
        select(UsageRecord.agent_key, func.sum(UsageRecord.total_tokens))
        .where(UsageRecord.tenant_id == current)
        .group_by(UsageRecord.agent_key)
    ).all()
    requests = int(
        session.scalar(
            select(func.count()).select_from(UsageRecord).where(UsageRecord.tenant_id == current)
        )
        or 0
    )
    return {
        "period": datetime.now(timezone.utc).strftime("%Y-%m"),
        "tokens_used": monthly_total(session),
        "tokens_limit": limit,
        "requests": requests,
        "rpm_limit": rpm,
        "agents": [{"key": key, "tokens": int(total or 0)} for key, total in rows],
    }
