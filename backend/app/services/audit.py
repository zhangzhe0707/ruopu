"""审计写入：所有敏感动作统一从这里落库。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.security import new_id
from app.core.tenant_context import require, tenant_id
from app.models.extension import AuditLog


def log(
    session: Session,
    *,
    action: str,
    target: str = "",
    status: str = "ok",
    detail: Any = "",
    actor_id: str | None = None,
    actor_label: str = "",
) -> AuditLog:
    context = require(session)
    if isinstance(detail, (dict, list)):
        detail_text = json.dumps(detail, ensure_ascii=False)
    else:
        detail_text = str(detail or "")
    row = AuditLog(
        id=new_id("aud"),
        tenant_id=context.tenant_id,
        actor_id=actor_id or context.user_id,
        actor_label=actor_label,
        action=action[:80],
        target=str(target)[:200],
        status=status[:24],
        detail=detail_text[:4000],
    )
    session.add(row)
    session.flush()
    return row


def list_entries(
    session: Session,
    *,
    keyword: str = "",
    since: str | None = None,
    until: str | None = None,
    limit: int = 200,
) -> list[dict]:
    current = tenant_id(session)
    stmt = select(AuditLog).where(AuditLog.tenant_id == current).order_by(AuditLog.created_at.desc()).limit(limit)
    # 关键词必须在 SQL 里过滤，不能先取最新 N 条再在内存里筛：
    # 审计表动辄几百上千行，先截断会让「查三周前那次失败登录」直接查不到。
    if keyword:
        needle = f"%{keyword.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(AuditLog.action).like(needle),
                func.lower(AuditLog.target).like(needle),
                func.lower(func.coalesce(AuditLog.actor_label, "")).like(needle),
            )
        )
    rows = list(session.scalars(stmt))
    if since:
        rows = [row for row in rows if str(row.created_at.isoformat()) >= since]
    if until:
        rows = [row for row in rows if str(row.created_at.isoformat()) <= until]
    return [
        {
            "id": row.id,
            "actor": row.actor_label or row.actor_id or "system",
            "action": row.action,
            "target": row.target,
            "status": row.status,
            "detail": row.detail,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
