"""回合状态查询与手动对账。

两条接口都只作用于当前租户，不提供跨租户视图——跨租户运营属于 /ops。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.config import get_settings
from app.core.errors import ValidationError
from app.core.tenant_context import require_role
from app.models.runtime_turn import RuntimeTurn
from app.services import reconcile
from app.services import runtime_turns as turn_service

router = APIRouter()


class ReconcileIn(BaseModel):
    # 允许测试缩短阈值；正式调用不传即用配置值
    threshold_seconds: int | None = Field(default=None, ge=1, le=86400)


@router.get("/runtime/turns")
def list_turns(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: str | None = Query(default=None),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    require_role(session, "member")
    tenant_id = principal.tenant.id
    conditions = [RuntimeTurn.tenant_id == tenant_id]
    if status:
        if status not in turn_service.TURN_STATUSES:
            raise ValidationError(f"status 只能是 {'/'.join(turn_service.TURN_STATUSES)}")
        conditions.append(RuntimeTurn.status == status)

    total = int(session.scalar(select(func.count()).select_from(RuntimeTurn).where(*conditions)) or 0)
    rows = list(
        session.scalars(
            select(RuntimeTurn)
            .where(*conditions)
            .order_by(RuntimeTurn.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return {
        "items": [turn_service.snapshot(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/runtime/reconcile")
def run_reconcile(
    payload: ReconcileIn | None = None,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    require_role(session, "admin")
    settings = get_settings()
    threshold = (payload.threshold_seconds if payload else None) or settings.turn_stale_seconds
    result = reconcile.reconcile_tenant(
        session,
        tenant_id=principal.tenant.id,
        threshold_seconds=int(threshold),
        actor=principal.user.id,
    )
    return result
