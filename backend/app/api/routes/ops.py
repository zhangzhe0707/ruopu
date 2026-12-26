"""平台运营接口：跨租户总览、详情与状态变更。

整组路由只经 `require_platform_operator` 校验（角色 + 运维租户双重条件）。
写入面只有一个字段：tenant.status。不存在修改套餐、配额、隔离形态或品牌的入口。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import Principal, db_session, require_platform_operator
from app.services import login_guard, platform_ops

router = APIRouter()


class TenantStatusIn(BaseModel):
    status: str
    reason: str = ""


@router.get("/ops/login-attempts")
def login_attempts(
    limit: int = Query(default=50, ge=1, le=200),
    scope: str = Query(default=""),
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> list[dict]:
    """跨租户的失败登录清单：租户审计覆盖不到「未注册邮箱」的那一半。"""

    return login_guard.recent_attempts(session, limit=limit, scope=scope)


@router.get("/ops/tenants")
def list_tenants(
    keyword: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    return platform_ops.list_tenants(session, keyword=keyword, page=page, page_size=page_size)


@router.get("/ops/tenants/{tenant_id}")
def tenant_detail(
    tenant_id: str,
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    return platform_ops.tenant_detail(session, tenant_id)


@router.post("/ops/tenants/{tenant_id}/status")
def change_status(
    tenant_id: str,
    payload: TenantStatusIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    return platform_ops.set_tenant_status(
        session,
        tenant_id=tenant_id,
        status=payload.status,
        reason=payload.reason,
        operator={"tenant_id": principal.tenant_id, "user_id": principal.user.id},
    )
