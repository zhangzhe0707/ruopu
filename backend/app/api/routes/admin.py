"""租户管理路由：成员、角色与租户设置。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import tenant_admin, tenant_models
from app.services.runtime_endpoint import resolve_runtime_endpoint

router = APIRouter()


class MemberIn(BaseModel):
    email: str
    role: str = "member"
    display_name: str = ""
    password: str = ""


class MemberPatch(BaseModel):
    role: str | None = None
    status: str | None = None


class TenantPatch(BaseModel):
    name: str | None = None
    monthly_token_limit: int | None = None
    rpm_limit: int | None = None
    seat_limit: int | None = None
    plan: str | None = None
    is_dedicated: bool | None = None
    branding: dict | None = None


class ModelConfigIn(BaseModel):
    """租户模型接入配置。

    密钥有两条路：`api_key`（服务端加密后落库，自助录入）或 `api_key_env`
    （只登记变量名，兼容既有部署）。

    extra="forbid" 仍然保留：只有这里显式声明的字段会被接受，`secret`、
    `password` 之类的字段一律 422——避免「把密钥顺手塞进任意字段」这种扩散。
    """

    model_config = ConfigDict(extra="forbid")

    base_url: str = ""
    model: str = ""
    embedding_model: str = ""
    api_key_env: str = ""
    # 写入即覆盖；留空表示不改动已存密钥（不是「清空」，清空用 clear_api_key）
    api_key: str = ""
    clear_api_key: bool = False
    enabled: bool = False


def _member(row) -> dict:  # noqa: ANN001
    return {
        "id": row.id,
        "email": row.email,
        "display_name": row.display_name,
        "role": row.role,
        "status": row.status,
        "created_at": row.created_at.isoformat(),
    }


@router.get("/admin/members")
def list_members(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return [_member(row) for row in tenant_admin.list_members(session)]


@router.post("/admin/members")
def add_member(
    payload: MemberIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    user, initial_password = tenant_admin.add_member(
        session,
        email=payload.email,
        role=payload.role,
        display_name=payload.display_name,
        password=payload.password,
    )
    session.commit()
    return {**_member(user), "initial_password": initial_password}


@router.patch("/admin/members/{user_id}")
def patch_member(
    user_id: str,
    payload: MemberPatch,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    user = tenant_admin.update_member(session, user_id, role=payload.role, status=payload.status)
    session.commit()
    return _member(user)


@router.get("/admin/tenant")
def get_tenant(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    tenant = tenant_admin.get_tenant(session)
    endpoint = resolve_runtime_endpoint(session, tenant_id=tenant.id)
    return {
        "id": tenant.id,
        "name": tenant.name,
        "slug": tenant.slug,
        "plan": tenant.plan,
        "status": tenant.status,
        "seat_limit": tenant.seat_limit,
        "monthly_token_limit": tenant.monthly_token_limit,
        "rpm_limit": tenant.rpm_limit,
        "is_dedicated": tenant.is_dedicated,
        # 只读：独享标记是否真的生效（fallback 表示在共享池跑）
        "runtime_endpoint": endpoint.public(),
        "branding": json.loads(tenant.branding or "{}"),
    }


@router.patch("/admin/tenant")
def patch_tenant(
    payload: TenantPatch,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    tenant = tenant_admin.update_tenant(
        session,
        name=payload.name,
        monthly_token_limit=payload.monthly_token_limit,
        rpm_limit=payload.rpm_limit,
        seat_limit=payload.seat_limit,
        plan=payload.plan,
        is_dedicated=payload.is_dedicated,
        branding=payload.branding,
    )
    session.commit()
    return {
        "id": tenant.id,
        "name": tenant.name,
        "plan": tenant.plan,
        "is_dedicated": tenant.is_dedicated,
        "branding": json.loads(tenant.branding or "{}"),
        "monthly_token_limit": tenant.monthly_token_limit,
    }


@router.get("/admin/model-config")
def get_model_config(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return tenant_models.get_config(session)


@router.put("/admin/model-config")
def put_model_config(
    payload: ModelConfigIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return tenant_models.update_config(
        session,
        base_url=payload.base_url,
        model=payload.model,
        embedding_model=payload.embedding_model,
        api_key_env=payload.api_key_env,
        enabled=payload.enabled,
        api_key=payload.api_key,
        clear_api_key=payload.clear_api_key,
    )
