"""认证路由：注册开通、引导初始化、登录、当前用户、API Key。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.timeutil import iso_utc
from app.models.tenant import User
from app.repositories import api_keys as api_keys_repo
from app.services import auth as auth_service
from app.services import login_guard

router = APIRouter()


class RegisterIn(BaseModel):
    email: str
    password: str
    display_name: str = ""
    tenant_name: str = ""
    tenant_slug: str | None = None


class LoginIn(BaseModel):
    email: str
    password: str


class ApiKeyIn(BaseModel):
    name: str = Field(default="默认密钥", max_length=120)


def _token_payload(token: str, expires_at: int, tenant, user: User) -> dict:
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "tenant": {"id": tenant.id, "name": tenant.name, "slug": tenant.slug},
        "user": {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name},
    }


@router.post("/auth/register")
def register(payload: RegisterIn, session: Session = Depends(db_session)) -> dict:
    tenant, user = auth_service.register(session, payload.model_dump())
    session.commit()
    token, expires_at = auth_service.sign_token(
        {"sub": user.id, "tid": tenant.id, "role": user.role, "email": user.email},
        get_settings().jwt_secret,
        get_settings().token_ttl_seconds,
    )
    return _token_payload(token, expires_at, tenant, user)


@router.post("/auth/bootstrap")
def bootstrap(payload: RegisterIn, session: Session = Depends(db_session)) -> dict:
    tenant, user = auth_service.bootstrap_private(session, payload.model_dump())
    session.commit()
    token, expires_at = auth_service.sign_token(
        {"sub": user.id, "tid": tenant.id, "role": user.role, "email": user.email},
        get_settings().jwt_secret,
        get_settings().token_ttl_seconds,
    )
    return _token_payload(token, expires_at, tenant, user)


@router.post("/auth/login")
def login(payload: LoginIn, request: Request, session: Session = Depends(db_session)) -> dict:
    # 来源地址用于登录防爆破的 IP 维度；账号维度在服务层按邮箱哈希计数。
    token, expires_at, tenant, user = auth_service.login(
        session, payload.email, payload.password, client_ip=login_guard.client_ip(request)
    )
    session.commit()
    return _token_payload(token, expires_at, tenant, user)


@router.get("/auth/me")
def me(principal: Principal = Depends(current_principal)) -> dict:
    settings = get_settings()
    return {
        "user_id": principal.user.id,
        "email": principal.user.email,
        "display_name": principal.user.display_name,
        "role": principal.user.role,
        "tenant_id": principal.tenant.id,
        "tenant_name": principal.tenant.name,
        "tenant_slug": principal.tenant.slug,
        "sales_mode": settings.sales_mode,
        "via": principal.context.via,
    }


@router.post("/auth/api-keys")
def create_api_key(
    payload: ApiKeyIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    key, plaintext = auth_service.issue_api_key(session, user_id=principal.user.id, name=payload.name)
    session.commit()
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "secret": plaintext,
        "note": "密钥明文仅此一次返回，请立即保存",
    }


@router.get("/auth/api-keys")
def list_api_keys(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    rows = api_keys_repo.list_keys(session, user_id=principal.user.id)
    return [
        {
            "id": row.id,
            "name": row.name,
            "prefix": row.prefix,
            "created_at": row.created_at.isoformat(),
            "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
            "revoked": bool(row.revoked_at),
        }
        for row in rows
    ]


@router.post("/auth/api-keys/{key_id}/revoke")
def revoke_api_key(
    key_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """停用当前用户的某把密钥。幂等：重复调用返回同一停用时间。"""

    row = api_keys_repo.get_for_user(session, key_id, user_id=principal.user.id)
    if row is None:
        raise NotFound("密钥不存在")

    if row.revoked_at is None:
        # 与其他时间列保持一致：存朴素 UTC，避免首次响应带时区、重读后不带时区
        row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.flush()
        from app.services import audit as audit_service

        audit_service.log(
            session,
            action="api_key.revoke",
            target=row.prefix,
            detail={"key_id": row.id, "name": row.name},
        )
        session.commit()

    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "revoked": True,
        # 首次停用与重复停用必须渲染成同一个字符串：SQLite 读回朴素值、
        # PostgreSQL 读回带时区值，直接 isoformat 会差一个 "+00:00"。
        "revoked_at": iso_utc(row.revoked_at),
    }
