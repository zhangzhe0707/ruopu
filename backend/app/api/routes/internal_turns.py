"""回合心跳：agent-runtime 在回合执行期间刷新 runtime_turns.heartbeat_at。

只做一件事：把存活信号写进权威表。它不推进业务状态，也不产生用户可见内容，
因此即使丢失若干次心跳，也只影响「何时判定悬挂」的时机，不影响数据正确性。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from app.api.deps import db_session
from app.core.errors import NotFound, Unauthorized
from app.core.internal_auth import require_internal_token
from app.core.tenant_context import TenantContext, bound
from app.services import runtime_turns as turn_service

router = APIRouter()


@router.post("/internal/runtime/turns/{turn_id}/heartbeat")
def heartbeat(
    turn_id: str,
    session: Session = Depends(db_session),
    x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict:
    require_internal_token(x_internal_token)
    if not x_tenant_id:
        raise Unauthorized("缺少 X-Tenant-Id")
    # 租户来自内部令牌保护的头，可信：先绑定再读。否则行级安全会把
    # 「按 turn_id 读回合」挡成 404，心跳全部失效（悬挂判定随之误判）。
    with bound(session, TenantContext(tenant_id=str(x_tenant_id), role="member", via="internal")):
        row = turn_service.heartbeat(session, turn_id, tenant_id=x_tenant_id)
        if row is None:
            raise NotFound("回合不存在")
        session.commit()
        return {
            "ok": True,
            "turn_id": row.turn_id,
            "status": row.status,
            "heartbeat_at": turn_service.snapshot(row)["heartbeat_at"],
        }
