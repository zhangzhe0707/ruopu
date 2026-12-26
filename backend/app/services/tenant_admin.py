"""租户管理服务：成员、角色与租户设置。"""

from __future__ import annotations

import secrets

from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotFound, ValidationError
from app.core.passwords import validate_password
from app.core.security import hash_password, new_id
from app.core.tenant_context import PLATFORM_OPERATOR_ROLE, require, require_role
from app.models.tenant import Tenant, User
from app.repositories import tenants as tenants_repo
from app.repositories import users as users_repo

ROLES = {"owner", "admin", "member"}


def list_members(session: Session) -> list[User]:
    require_role(session, "member")
    return users_repo.list_members(session)


def add_member(session: Session, *, email: str, role: str, display_name: str = "", password: str = "") -> tuple[User, str]:
    require_role(session, "admin")
    role = str(role or "member").strip().lower()
    if role == PLATFORM_OPERATOR_ROLE:
        raise ValidationError("平台运营角色不能通过租户成员接口分配")
    if role not in ROLES:
        raise ValidationError("角色只能是 owner/admin/member")
    if role == "owner":
        require_role(session, "owner")

    normalized = str(email or "").strip().lower()
    if "@" not in normalized:
        raise ValidationError("邮箱格式不正确")
    if users_repo.get_by_email(session, normalized):
        raise Conflict("该邮箱已在本租户中存在")

    # 管理员指定的初始口令必须过统一策略；不指定时由系统生成强随机口令。
    # 之前这里直接 `password or token_urlsafe(12)`，`123` 会被原样接受并可用于登录
    # ——前端「至少 8 位」只是提示，绕开页面直接调接口就失效了。
    initial = validate_password(password, field="初始密码") if password else secrets.token_urlsafe(12)
    digest, salt = hash_password(initial)
    ctx = require(session)
    user = User(
        id=new_id("usr"),
        tenant_id=ctx.tenant_id,
        email=normalized,
        display_name=(display_name or normalized.split("@")[0])[:120],
        password_hash=digest,
        password_salt=salt,
        role=role,
        status="active",
    )
    users_repo.add(session, user)
    from app.services import audit as audit_service

    audit_service.log(session, action="member.add", target=user.email, detail={"role": role})
    return user, initial


def update_member(session: Session, user_id: str, *, role: str | None = None, status: str | None = None) -> User:
    require_role(session, "admin")
    user = users_repo.get(session, user_id)
    if not user:
        raise NotFound("成员不存在")

    ctx = require(session)
    if role is not None:
        role = str(role).strip().lower()
        if role == PLATFORM_OPERATOR_ROLE:
            raise ValidationError("平台运营角色不能通过租户成员接口分配")
        if role not in ROLES:
            raise ValidationError("角色只能是 owner/admin/member")
        if role == "owner" and not ctx.has_role("owner"):
            raise Forbidden("只有 owner 可以授予 owner 角色")
        if user.role == "owner" and role != "owner":
            if users_repo.count_owners(session) <= 1:
                raise Conflict("租户至少需要保留一名 owner")
        user.role = role

    if status is not None:
        status = str(status).strip().lower()
        if status not in {"active", "disabled"}:
            raise ValidationError("状态只能是 active 或 disabled")
        if user.role == "owner" and status == "disabled":
            if users_repo.count_owners(session) <= 1:
                raise Conflict("租户至少需要保留一名可用 owner")
        user.status = status

    session.flush()
    from app.services import audit as audit_service

    audit_service.log(
        session, action="member.update", target=user.email, detail={"role": user.role, "status": user.status}
    )
    return user


def get_tenant(session: Session) -> Tenant:
    ctx = require(session)
    tenant = tenants_repo.get_by_id(session, ctx.tenant_id)
    if not tenant:
        raise NotFound("租户不存在")
    return tenant


def update_tenant(session: Session, *, name: str | None = None, monthly_token_limit: int | None = None,
                  rpm_limit: int | None = None, seat_limit: int | None = None,
                  plan: str | None = None, is_dedicated: bool | None = None,
                  branding: dict | None = None) -> Tenant:
    require_role(session, "admin")
    tenant = get_tenant(session)
    if name is not None:
        value = str(name).strip()
        if not value:
            raise ValidationError("租户名称不能为空")
        tenant.name = value[:160]
    if monthly_token_limit is not None:
        if int(monthly_token_limit) < 0:
            raise ValidationError("token 上限不能为负")
        tenant.monthly_token_limit = int(monthly_token_limit)
    if rpm_limit is not None:
        if int(rpm_limit) < 1:
            raise ValidationError("RPM 上限必须大于 0")
        tenant.rpm_limit = int(rpm_limit)
    if seat_limit is not None:
        if int(seat_limit) < users_repo.count_members(session):
            raise ValidationError("席位上限不能小于当前成员数")
        tenant.seat_limit = int(seat_limit)
    if plan is not None:
        value = str(plan).strip().lower()
        if not value or len(value) > 32:
            raise ValidationError("套餐标识不能为空且不超过 32 字符")
        tenant.plan = value
    if is_dedicated is not None:
        tenant.is_dedicated = bool(is_dedicated)
    if branding is not None:
        import json

        encoded = json.dumps(branding, ensure_ascii=False)
        if len(encoded) > 2000:
            raise ValidationError("品牌配置过大（上限 2000 字符）")
        tenant.branding = encoded
    session.flush()
    from app.services import audit as audit_service

    audit_service.log(
        session,
        action="tenant.update",
        target=tenant.id,
        detail={
            "monthly_token_limit": tenant.monthly_token_limit,
            "rpm_limit": tenant.rpm_limit,
            "seat_limit": tenant.seat_limit,
        },
    )
    return tenant
