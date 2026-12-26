"""平台运营身份：内部运维租户与首个运营员的引导创建。

设计要点：
- 运营员归属内部运维租户 `ruopu-ops`，角色 `platform_operator`。跨租户接口同时校验
  「角色」与「运维租户」两个条件，任一不满足即拒绝。
- 首个运营员由环境变量引导：`PLATFORM_OPERATOR_EMAIL` 与 `PLATFORM_OPERATOR_PASSWORD`。
  已存在时只校正角色与状态，**不覆盖已有口令**，避免每次启动把用户改过的口令重置。
- 口令只用于建号，不写日志、不回显、不进入任何接口响应。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFound, ValidationError
from app.core.security import hash_password, new_id
from app.core.tenant_context import PLATFORM_OPERATOR_ROLE, TenantContext, bound, cross_tenant
from app.models.conversation import ChatSession
from app.models.extension import Approval
from app.models.knowledge import Document
from app.models.tenant import Tenant, User
from app.models.usage import UsageRecord
from app.repositories import tenants as tenants_repo
from app.repositories import users as users_repo

OPS_TENANT_SLUG = "ruopu-ops"
OPS_TENANT_NAME = "Ruopu Operations"
ALLOWED_STATUS = {"active", "suspended"}


@cross_tenant
def ops_tenant(session: Session) -> Tenant | None:
    """内部运维租户：按 slug 跨租户查找，调用点必须已校验平台运营身份。"""

    return tenants_repo.get_by_slug(session, OPS_TENANT_SLUG)


@cross_tenant
def ensure_operator(session: Session) -> dict:
    """按环境变量幂等引导运维租户与运营员。

    返回结构化结果供启动日志使用：只包含是否新建与对象 id，
    不包含口令或邮箱明文。
    """

    settings = get_settings()
    email = (settings.platform_operator_email or "").strip().lower()
    password = settings.platform_operator_password or ""
    if not email or not password:
        return {"configured": False, "created_tenant": False, "created_user": False}

    tenant = ops_tenant(session)
    created_tenant = False
    if tenant is None:
        tenant = Tenant(
            id=new_id("ten"),
            slug=OPS_TENANT_SLUG,
            name=OPS_TENANT_NAME,
            plan="internal",
            status="active",
            seat_limit=10,
            monthly_token_limit=0,
            rpm_limit=0,
            is_dedicated=True,
        )
        session.add(tenant)
        session.flush()
        created_tenant = True

    created_user = False
    with bound(session, TenantContext(tenant_id=tenant.id, role=PLATFORM_OPERATOR_ROLE, via="bootstrap")):
        user = users_repo.get_by_email(session, email)
        if user is None:
            digest, salt = hash_password(password)
            user = User(
                id=new_id("usr"),
                tenant_id=tenant.id,
                email=email,
                display_name="平台运营",
                password_hash=digest,
                password_salt=salt,
                role=PLATFORM_OPERATOR_ROLE,
                status="active",
            )
            users_repo.add(session, user)
            created_user = True
        else:
            # 只校正角色与状态；已有口令保持不变
            user.role = PLATFORM_OPERATOR_ROLE
            if user.status != "active":
                user.status = "active"
            session.flush()

    return {
        "configured": True,
        "created_tenant": created_tenant,
        "created_user": created_user,
        "tenant_id": tenant.id,
        "user_id": user.id,
    }


# ---------------------------------------------------------------------------
# 跨租户只读视图与状态变更
#
# 这些函数是唯一绕过 tenant_scope 的读取路径，必须只在 require_platform_operator
# 之后调用。写入面只有 tenant.status 一个字段。
# ---------------------------------------------------------------------------


def _since_30d() -> datetime:
    """SQLite 存朴素时间、PG 存带时区时间；统一用朴素 UTC 比较。"""

    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)


def _tenant_row(tenant: Tenant, *, members: int, documents: int, tokens_30d: int) -> dict:
    return {
        "id": tenant.id,
        "slug": tenant.slug,
        "name": tenant.name,
        "plan": tenant.plan,
        "status": tenant.status,
        "is_dedicated": bool(tenant.is_dedicated),
        "seat_limit": tenant.seat_limit,
        "monthly_token_limit": tenant.monthly_token_limit,
        "rpm_limit": tenant.rpm_limit,
        "created_at": tenant.created_at.isoformat(),
        "members": members,
        "documents": documents,
        "tokens_30d": tokens_30d,
    }


def _counts(session: Session, tenant_ids: list[str]) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    members: dict[str, int] = {}
    documents: dict[str, int] = {}
    tokens: dict[str, int] = {}
    if not tenant_ids:
        return members, documents, tokens

    for tenant_id, count in session.execute(
        select(User.tenant_id, func.count()).where(User.tenant_id.in_(tenant_ids)).group_by(User.tenant_id)
    ).all():
        members[str(tenant_id)] = int(count)

    for tenant_id, count in session.execute(
        select(Document.tenant_id, func.count()).where(Document.tenant_id.in_(tenant_ids)).group_by(Document.tenant_id)
    ).all():
        documents[str(tenant_id)] = int(count)

    for tenant_id, total in session.execute(
        select(UsageRecord.tenant_id, func.coalesce(func.sum(UsageRecord.total_tokens), 0))
        .where(UsageRecord.tenant_id.in_(tenant_ids), UsageRecord.created_at >= _since_30d())
        .group_by(UsageRecord.tenant_id)
    ).all():
        tokens[str(tenant_id)] = int(total or 0)

    return members, documents, tokens


@cross_tenant
def list_tenants(session: Session, *, keyword: str = "", page: int = 1, page_size: int = 20) -> dict:
    """租户总览：分页 + 可选关键字（名称或 slug）。内部运维租户不参与运营管理。"""

    page = max(1, int(page))
    page_size = min(100, max(1, int(page_size)))
    statement = select(Tenant).where(Tenant.slug != OPS_TENANT_SLUG)
    term = str(keyword or "").strip()
    if term:
        pattern = f"%{term}%"
        statement = statement.where(or_(Tenant.name.ilike(pattern), Tenant.slug.ilike(pattern)))

    total = int(session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    rows = list(
        session.scalars(
            statement.order_by(Tenant.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )
    )
    members, documents, tokens = _counts(session, [row.id for row in rows])
    return {
        "items": [
            _tenant_row(
                row,
                members=members.get(row.id, 0),
                documents=documents.get(row.id, 0),
                tokens_30d=tokens.get(row.id, 0),
            )
            for row in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@cross_tenant
def tenant_detail(session: Session, tenant_id: str) -> dict:
    tenant = session.get(Tenant, str(tenant_id))
    if tenant is None:
        raise NotFound("租户不存在")

    members, documents, tokens = _counts(session, [tenant.id])
    sessions = int(
        session.scalar(select(func.count()).select_from(ChatSession).where(ChatSession.tenant_id == tenant.id)) or 0
    )
    pending = int(
        session.scalar(
            select(func.count())
            .select_from(Approval)
            .where(Approval.tenant_id == tenant.id, Approval.status == "pending")
        )
        or 0
    )
    last_session_at = session.scalar(
        select(func.max(ChatSession.created_at)).where(ChatSession.tenant_id == tenant.id)
    )
    roles = {
        str(role): int(count)
        for role, count in session.execute(
            select(User.role, func.count()).where(User.tenant_id == tenant.id).group_by(User.role)
        ).all()
    }

    row = _tenant_row(
        tenant,
        members=members.get(tenant.id, 0),
        documents=documents.get(tenant.id, 0),
        tokens_30d=tokens.get(tenant.id, 0),
    )
    row.update(
        {
            "sessions": sessions,
            "pending_approvals": pending,
            "last_session_at": last_session_at.isoformat() if last_session_at else None,
            "roles": roles,
            "is_ops_tenant": tenant.slug == OPS_TENANT_SLUG,
        }
    )
    return row


@cross_tenant
def set_tenant_status(session: Session, *, tenant_id: str, status: str, reason: str, operator: dict) -> dict:
    """只改 status。请求体里的其它字段不会被读取或写入。"""

    target = str(status or "").strip().lower()
    if target not in ALLOWED_STATUS:
        raise ValidationError("状态只能是 active 或 suspended")

    tenant = session.get(Tenant, str(tenant_id))
    if tenant is None:
        raise NotFound("租户不存在")
    if tenant.slug == OPS_TENANT_SLUG:
        raise ValidationError("内部运维租户不可在运营台停用或恢复")

    before = tenant.status
    tenant.status = target
    session.flush()

    from app.services import audit as audit_service

    with bound(
        session,
        TenantContext(
            tenant_id=operator["tenant_id"],
            user_id=operator["user_id"],
            role=PLATFORM_OPERATOR_ROLE,
            via="operator",
        ),
    ):
        audit_service.log(
            session,
            action="ops.tenant.status",
            target=tenant.slug,
            detail={"from": before, "to": target, "reason": str(reason or "")[:200]},
        )
        # get_db() 不会自动提交：状态变更与审计必须在这里落库，
        # 否则请求结束时会话关闭、变更被丢弃（该缺陷由停用后仍可访问的用例暴露）。
        session.commit()

    return tenant_detail(session, tenant.id)
