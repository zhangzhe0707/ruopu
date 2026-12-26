"""租户管理、开放能力与开发者能力服务（FR-ADM-001..008 / FR-DEV-001..007）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import struct
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound, Unauthorized, ValidationError
from app.core.security import new_id, sign_token, verify_token
from app.core.tenant_context import (
    TenantContext,
    bound,
    cross_tenant,
    current,
    require,
    require_role,
)
from app.models.admin_dev import (
    App,
    AppRelease,
    ConfigEntry,
    DataExportJob,
    Department,
    DeveloperAccount,
    EventSubscription,
    IdpConfig,
    MfaFactor,
    Role,
    RolePermission,
    SandboxRun,
    SdkVersion,
    SystemVersion,
    TenantLifecycleEvent,
    ToolSchema,
    UserAttribute,
)
from app.models.extension import Skill
from app.services import oidc as oidc_service
from app.services import sandbox as sandbox_service
from app.models.tenant import Tenant, User
from app.services import audit

LEVEL_ORDER = {"public": 0, "internal": 1, "confidential": 2, "secret": 3}
KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
EVENTS = {"chat.turn", "workflow.finished", "approval.decided", "document.ingested", "alert.triggered"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(text: str | None, default):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return default


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


# ---------------------------------------------------------------- ADM-001

def record_lifecycle(session: Session, *, event: str, note: str = "") -> dict:
    require_role(session, "owner")
    context = require(session)
    event = (event or "").strip()
    if event not in {"created", "suspended", "reactivated", "archived", "plan_changed"}:
        raise ValidationError("事件类型不合法")
    tenant = session.get(Tenant, context.tenant_id)
    if not tenant:
        raise NotFound("租户不存在")
    before = tenant.status
    mapping = {"suspended": "suspended", "reactivated": "active", "archived": "archived"}
    if event in mapping:
        tenant.status = mapping[event]
    row = TenantLifecycleEvent(
        id=new_id("tle"), tenant_id=context.tenant_id, event=event,
        from_status=before, to_status=tenant.status,
        note=str(note or "")[:600], actor=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="tenant.lifecycle", target=context.tenant_id,
              detail={"event": event, "from": before, "to": tenant.status})
    return {"event": row.event, "from_status": before, "to_status": tenant.status,
            "note": row.note, "at": row.created_at.isoformat()}


def list_lifecycle(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(TenantLifecycleEvent)
        .where(TenantLifecycleEvent.tenant_id == context.tenant_id)
        .order_by(TenantLifecycleEvent.created_at.desc())
    )
    return [
        {"event": row.event, "from_status": row.from_status, "to_status": row.to_status,
         "note": row.note, "actor": row.actor, "at": row.created_at.isoformat()}
        for row in rows
    ]


# ---------------------------------------------------------------- ADM-002

def create_department(session: Session, *, name: str, parent_id: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    name = (name or "").strip()
    if not name:
        raise ValidationError("请填写部门名称")
    exists = session.scalars(
        select(Department).where(
            Department.tenant_id == context.tenant_id, Department.name == name
        )
    ).first()
    if exists:
        raise Conflict("部门已存在")
    row = Department(
        id=new_id("dept"), tenant_id=context.tenant_id, name=name,
        parent_id=str(parent_id or "")[:64],
    )
    session.add(row)
    session.flush()
    audit.log(session, action="dept.create", target=name, detail={"parent_id": row.parent_id})
    return {"id": row.id, "name": row.name, "parent_id": row.parent_id}


def list_departments(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Department).where(Department.tenant_id == context.tenant_id)
        .order_by(Department.name)
    )
    return [{"id": row.id, "name": row.name, "parent_id": row.parent_id} for row in rows]


def set_user_attributes(session: Session, *, user_id: str, department: str = "",
                        job_level: str = "", data_level: str = "internal",
                        title: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    if data_level not in LEVEL_ORDER:
        raise ValidationError("数据等级只能是 public/internal/confidential/secret")
    user = session.get(User, user_id)
    if not user or user.tenant_id != context.tenant_id:
        raise NotFound("成员不存在")
    row = session.scalars(
        select(UserAttribute).where(
            UserAttribute.tenant_id == context.tenant_id, UserAttribute.user_id == user_id
        )
    ).first()
    if row is None:
        row = UserAttribute(
            id=new_id("uattr"), tenant_id=context.tenant_id, user_id=user_id
        )
        session.add(row)
    row.department = str(department or "")[:120]
    row.job_level = str(job_level or "")[:32]
    row.data_level = data_level
    row.title = str(title or "")[:120]
    session.flush()
    return {"user_id": user_id, "department": row.department, "job_level": row.job_level,
            "data_level": row.data_level, "title": row.title}


def list_user_attributes(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(UserAttribute).where(UserAttribute.tenant_id == context.tenant_id)
    )
    return [
        {"user_id": row.user_id, "department": row.department, "job_level": row.job_level,
         "data_level": row.data_level, "title": row.title}
        for row in rows
    ]


def check_access(session: Session, required_level: str) -> bool:
    """属性访问：按成员密级判断能否读取指定等级数据。"""
    context = require(session)
    if required_level not in LEVEL_ORDER:
        raise ValidationError("数据等级不合法")
    row = session.scalars(
        select(UserAttribute).where(
            UserAttribute.tenant_id == context.tenant_id,
            UserAttribute.user_id == (context.user_id or ""),
        )
    ).first()
    level = row.data_level if row else "public"
    return LEVEL_ORDER[level] >= LEVEL_ORDER[required_level]


# ---------------------------------------------------------------- ADM-003

def upsert_role(session: Session, *, key: str, name: str = "", permissions: list[str] | None = None) -> dict:
    require_role(session, "admin")
    context = require(session)
    key = (key or "").strip()
    if not KEY_RE.match(key):
        raise ValidationError("角色标识需以小写字母开头，只含小写字母、数字与 _ . -")
    row = session.scalars(
        select(Role).where(Role.tenant_id == context.tenant_id, Role.key == key)
    ).first()
    if row is None:
        row = Role(id=new_id("role"), tenant_id=context.tenant_id, key=key)
        session.add(row)
    row.name = str(name or key)[:120]
    for old in session.scalars(
        select(RolePermission).where(
            RolePermission.tenant_id == context.tenant_id, RolePermission.role_key == key
        )
    ):
        session.delete(old)
    for permission in sorted({str(item).strip() for item in permissions or [] if str(item).strip()}):
        session.add(
            RolePermission(
                id=new_id("rperm"), tenant_id=context.tenant_id,
                role_key=key, permission=permission[:64],
            )
        )
    session.flush()
    audit.log(session, action="role.update", target=key,
              detail={"permissions": sorted(permissions or [])})
    return {"key": key, "name": row.name, "permissions": sorted(permissions or [])}


def list_roles(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    roles = session.scalars(
        select(Role).where(Role.tenant_id == context.tenant_id).order_by(Role.key)
    )
    result = []
    for row in roles:
        perms = session.scalars(
            select(RolePermission.permission).where(
                RolePermission.tenant_id == context.tenant_id, RolePermission.role_key == row.key
            )
        )
        result.append({"key": row.key, "name": row.name, "permissions": list(perms)})
    return result


# ---------------------------------------------------------------- ADM-004

def upsert_idp(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    provider = str(payload.get("provider") or "").strip()
    secret_env = str(payload.get("secret_env") or "").strip()
    if not provider:
        raise ValidationError("请填写提供方标识")
    if secret_env and not ENV_RE.match(secret_env):
        raise ValidationError("密钥环境变量名不合法")
    row = session.scalars(
        select(IdpConfig).where(
            IdpConfig.tenant_id == context.tenant_id, IdpConfig.provider == provider
        )
    ).first()
    if row is None:
        row = IdpConfig(id=new_id("idp"), tenant_id=context.tenant_id, provider=provider)
        session.add(row)
    mode = str(payload.get("mode") or "local_oidc").strip().lower()
    if mode not in SSO_MODES:
        raise ValidationError("身份源模式只能是 local_oidc 或 oidc")
    issuer = str(payload.get("issuer") or "").strip()[:300]
    client_id = str(payload.get("client_id") or "").strip()[:120]
    if mode == "oidc":
        # 没有 issuer 就无从 discovery，没有 client_id 就无法校验受众——
        # 缺任一项，这层校验都会退化成「解析但什么都不验」，所以直接拒绝保存。
        if not issuer.startswith(("http://", "https://")):
            raise ValidationError("oidc 模式必须填写 http(s) 开头的 issuer")
        if not client_id:
            raise ValidationError("oidc 模式必须填写 client_id")
    row.issuer = issuer
    row.client_id = client_id
    row.secret_env = secret_env[:120]
    row.mode = mode
    row.mfa_required = bool(payload.get("mfa_required", False))
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    return {"provider": provider, "issuer": row.issuer, "client_id": row.client_id, "mode": row.mode,
            "mfa_required": row.mfa_required, "enabled": row.enabled,
            "secret_present": bool(os.environ.get(secret_env, "")) if secret_env else False}


def list_idps(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(IdpConfig).where(IdpConfig.tenant_id == context.tenant_id)
        .order_by(IdpConfig.provider)
    )
    return [
        {"provider": row.provider, "issuer": row.issuer, "mode": row.mode,
         "mfa_required": row.mfa_required, "enabled": row.enabled,
         "secret_present": bool(os.environ.get(row.secret_env, "")) if row.secret_env else False}
        for row in rows
    ]


def issue_session(session: Session, tenant: Tenant, user: User) -> dict:
    settings = get_settings()
    ttl = int(getattr(settings, "access_token_ttl_seconds", 3600) or 3600)
    token, expires_at = sign_token(
        {"sub": user.id, "tid": tenant.id, "role": user.role, "email": user.email},
        settings.jwt_secret, ttl,
    )
    return {"access_token": token, "token_type": "bearer", "expires_at": expires_at,
            "user": {"id": user.id, "email": user.email, "role": user.role}}


SSO_MODES = ("local_oidc", "oidc")


def _verify_local_assertion(idp: IdpConfig, email: str, exp: int, assertion: str) -> str:
    """离线用的 HMAC 断言：只证明「调用方知道密钥」，不构成真实身份认证。"""

    secret = os.environ.get(idp.secret_env, "")
    if not secret:
        raise ValidationError("身份源密钥未在环境中配置")
    address = str(email or "").strip()
    if not address:
        raise ValidationError("local_oidc 模式必须提供 email")
    if int(exp or 0) < int(_now().timestamp()):
        raise Unauthorized("断言已过期")
    expected = hmac.new(secret.encode(), f"{address}:{int(exp)}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(assertion or "")):
        raise Unauthorized("断言签名无效")
    return address


@cross_tenant
def _resolve_sso_tenant(session: Session, hint: str) -> Tenant:
    """未登录时用租户标识（id 或 slug）定位身份源所属租户。

    这里必须跨租户查：调用方还没有令牌，也就没有租户上下文。认证成功后
    后续所有读取都在该租户作用域内进行。
    """

    key = str(hint or "").strip()
    if not key:
        raise ValidationError("未登录调用 SSO 需提供租户标识（tenant 字段：id 或 slug）")
    tenant = session.scalars(
        select(Tenant).where(or_(Tenant.id == key, Tenant.slug == key))
    ).first()
    if tenant is None or tenant.status != "active":
        raise Unauthorized("租户不存在或已停用")
    return tenant


def sso_login(
    session: Session,
    *,
    provider: str,
    email: str,
    exp: int,
    assertion: str,
    tenant_hint: str = "",
) -> dict:
    """SSO 登录：已登录时按当前租户，未登录时按 tenant_hint 解析租户。"""

    if current(session) is not None:
        return _sso_login_bound(session, provider=provider, email=email, exp=exp, assertion=assertion)
    tenant = _resolve_sso_tenant(session, tenant_hint)
    with bound(session, TenantContext(tenant_id=tenant.id, role="member", via="sso")):
        return _sso_login_bound(session, provider=provider, email=email, exp=exp, assertion=assertion)


def _sso_login_bound(session: Session, *, provider: str, email: str, exp: int, assertion: str) -> dict:
    context = require(session)
    idp = session.scalars(
        select(IdpConfig).where(
            IdpConfig.tenant_id == context.tenant_id, IdpConfig.provider == provider
        )
    ).first()
    if not idp or not idp.enabled:
        raise NotFound("身份源不存在或已停用")

    mode = str(idp.mode or "local_oidc").strip().lower()
    claims: dict = {}
    if mode == "local_oidc":
        email = _verify_local_assertion(idp, email, exp, assertion)
    elif mode == "oidc":
        # 真实 IdP：服务端按 JWKS 验签并核对 iss/aud/exp，账号取自已验证的声明。
        claims = oidc_service.verify_id_token(
            assertion, issuer=idp.issuer, client_id=idp.client_id
        )
        email = str(email or "").strip() or oidc_service.email_from_claims(claims)
        if not email:
            raise Unauthorized("ID Token 中没有可用的账号标识（email / preferred_username）")
    else:
        raise ValidationError("身份源模式只能是 local_oidc 或 oidc")

    user = session.scalars(
        select(User).where(User.tenant_id == context.tenant_id, User.email == email)
    ).first()
    if not user or user.status != "active":
        raise Unauthorized("账号不存在或已停用")
    tenant = session.get(Tenant, context.tenant_id)
    factor = session.scalars(
        select(MfaFactor).where(
            MfaFactor.tenant_id == context.tenant_id, MfaFactor.user_id == user.id,
            MfaFactor.confirmed.is_(True), MfaFactor.enabled.is_(True),
        )
    ).first()
    audit.log(session, action="auth.sso.login", target=email,
              detail={
                  "provider": provider,
                  "mode": mode,
                  "issuer": idp.issuer,
                  # 只记 sub 前缀，令牌本身不落库也不写日志
                  "subject": str(claims.get("sub") or "")[:32],
                  "mfa": bool(factor),
              })
    if idp.mfa_required and factor:
        settings = get_settings()
        challenge, _ = sign_token(
            {"sub": user.id, "tid": tenant.id, "scope": "mfa"}, settings.jwt_secret, 300
        )
        return {"mfa_required": True, "challenge": challenge}
    return {"mfa_required": False, **issue_session(session, tenant, user)}


def _totp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32 + "=" * ((8 - len(secret_b32) % 8) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{code % 1000000:06d}"


def mfa_verify(session: Session, *, challenge: str, code: str) -> dict:
    settings = get_settings()
    try:
        payload = verify_token(challenge, settings.jwt_secret)
    except Exception:  # noqa: BLE001
        raise Unauthorized("多因素挑战无效或已过期") from None
    if payload.get("scope") != "mfa":
        raise Unauthorized("挑战用途不正确")
    user = session.get(User, payload.get("sub"))
    if not user or user.tenant_id != payload.get("tid"):
        raise Unauthorized("账号不存在")
    factor = session.scalars(
        select(MfaFactor).where(
            MfaFactor.tenant_id == user.tenant_id, MfaFactor.user_id == user.id,
            MfaFactor.confirmed.is_(True), MfaFactor.enabled.is_(True),
        )
    ).first()
    if not factor:
        raise Conflict("该账号没有已确认的多因素凭据")
    secret = os.environ.get(factor.secret_env, "")
    if not secret:
        raise ValidationError("多因素密钥未在环境中配置")
    counter = int(_now().timestamp() // 30)
    if not any(_totp(secret, counter + delta) == str(code or "").strip() for delta in (-1, 0, 1)):
        raise Unauthorized("验证码不正确")
    tenant = session.get(Tenant, user.tenant_id)
    return issue_session(session, tenant, user)


def set_mfa_factor(session: Session, *, user_id: str, secret_env: str,
                   confirmed: bool = False) -> dict:
    require_role(session, "admin")
    context = require(session)
    if not ENV_RE.match(secret_env or ""):
        raise ValidationError("密钥环境变量名不合法")
    user = session.get(User, user_id)
    if not user or user.tenant_id != context.tenant_id:
        raise NotFound("成员不存在")
    row = session.scalars(
        select(MfaFactor).where(
            MfaFactor.tenant_id == context.tenant_id, MfaFactor.user_id == user_id,
            MfaFactor.kind == "totp",
        )
    ).first()
    if row is None:
        row = MfaFactor(
            id=new_id("mfa"), tenant_id=context.tenant_id, user_id=user_id,
            kind="totp", secret_env=secret_env,
        )
        session.add(row)
    row.secret_env = secret_env
    row.confirmed = bool(confirmed)
    row.enabled = True
    session.flush()
    return {"user_id": user_id, "kind": "totp", "confirmed": row.confirmed,
            "secret_present": bool(os.environ.get(secret_env, ""))}


# ---------------------------------------------------------------- ADM-005

def upsert_config(session: Session, *, key: str, value: str, scope: str = "feature",
                  secret: bool = False) -> dict:
    require_role(session, "admin")
    context = require(session)
    key = (key or "").strip()
    if not key:
        raise ValidationError("请填写配置键")
    if scope not in {"system", "feature"}:
        raise ValidationError("配置范围只能是 system 或 feature")
    row = session.scalars(
        select(ConfigEntry).where(
            ConfigEntry.tenant_id == context.tenant_id, ConfigEntry.key == key
        )
    ).first()
    if row is None:
        row = ConfigEntry(id=new_id("cfg"), tenant_id=context.tenant_id, key=key)
        session.add(row)
    row.value = str(value or "")
    row.scope = scope
    row.secret = bool(secret)
    row.updated_by = context.user_id or ""
    session.flush()
    audit.log(session, action="config.update", target=key,
              detail={"scope": scope, "secret": bool(secret)})
    return {"key": key, "value": "******" if row.secret else row.value,
            "scope": scope, "secret": row.secret}


def list_config(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(ConfigEntry).where(ConfigEntry.tenant_id == context.tenant_id)
        .order_by(ConfigEntry.key)
    )
    return [
        {"key": row.key, "value": "******" if row.secret else row.value,
         "scope": row.scope, "secret": row.secret}
        for row in rows
    ]


# ---------------------------------------------------------------- ADM-006

def mark_audit_export(session: Session, *, rows: int) -> None:
    audit.log(session, action="audit.export", target="audit.csv", detail={"rows": rows})


# ---------------------------------------------------------------- ADM-007

def request_export(session: Session, *, data_type: str, fmt: str = "json") -> dict:
    require_role(session, "admin")
    context = require(session)
    if data_type not in {"chat", "documents", "audit", "usage"}:
        raise ValidationError("数据类型只能是 chat / documents / audit / usage")
    if fmt not in {"json", "csv"}:
        raise ValidationError("导出格式只能是 json 或 csv")
    row = DataExportJob(
        id=new_id("dexp"), tenant_id=context.tenant_id, data_type=data_type,
        fmt=fmt, status="queued", requested_by=context.user_id or "",
        note="导出任务已登记；本机未启用对象存储，产物需在启用后生成",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="data.export.request", target=data_type,
              detail={"job_id": row.id, "format": fmt})
    return {"id": row.id, "data_type": data_type, "format": fmt, "status": row.status,
            "note": row.note}


def list_exports(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(DataExportJob).where(DataExportJob.tenant_id == context.tenant_id)
        .order_by(DataExportJob.created_at.desc())
    )
    return [
        {"id": row.id, "data_type": row.data_type, "format": row.fmt,
         "status": row.status, "note": row.note, "at": row.created_at.isoformat()}
        for row in rows
    ]


# ---------------------------------------------------------------- ADM-008

def system_info(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    settings = get_settings()
    versions = list(
        session.scalars(
            select(SystemVersion).where(SystemVersion.tenant_id == context.tenant_id)
            .order_by(SystemVersion.created_at.desc())
        )
    )
    return {
        "app": "Ruopu",
        "sales_mode": settings.sales_mode,
        "database": "sqlite" if settings.is_sqlite else "postgresql",
        "llm_configured": bool(settings.llm_configured),
        "versions": [
            {"component": row.component, "version": row.version,
             "note": row.note, "at": row.created_at.isoformat()}
            for row in versions
        ],
    }


def record_version(session: Session, *, component: str, version: str, note: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    if not str(component or "").strip() or not str(version or "").strip():
        raise ValidationError("组件与版本号不能为空")
    row = SystemVersion(
        id=new_id("sver"), tenant_id=context.tenant_id,
        component=str(component)[:64], version=str(version)[:64],
        note=str(note or "")[:300], recorded_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="system.upgrade.record", target=row.component,
              detail={"version": row.version})
    return {"component": row.component, "version": row.version, "note": row.note}


# ---------------------------------------------------------------- DEV-002

def publish_sdk(session: Session, *, name: str, version: str, checksum: str = "",
                url: str = "", notes: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    if not str(name or "").strip() or not str(version or "").strip():
        raise ValidationError("SDK 名称与版本不能为空")
    exists = session.scalars(
        select(SdkVersion).where(
            SdkVersion.tenant_id == context.tenant_id,
            SdkVersion.name == name, SdkVersion.version == version,
        )
    ).first()
    if exists:
        raise Conflict("该版本已发布")
    row = SdkVersion(
        id=new_id("sdk"), tenant_id=context.tenant_id, name=str(name)[:64],
        version=str(version)[:32], checksum=str(checksum or "")[:128],
        url=str(url or "")[:400], notes=str(notes or "")[:600],
        published_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="sdk.version.publish", target=name,
              detail={"version": row.version})
    return {"name": row.name, "version": row.version, "url": row.url,
            "checksum": row.checksum}


def list_sdk(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(SdkVersion).where(SdkVersion.tenant_id == context.tenant_id)
        .order_by(SdkVersion.name, SdkVersion.created_at.desc())
    )
    return [{"name": row.name, "version": row.version, "url": row.url,
             "checksum": row.checksum, "notes": row.notes} for row in rows]


# ---------------------------------------------------------------- DEV-003

def upsert_tool_schema(session: Session, skill_key: str, schema: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    skill = session.scalars(
        select(Skill).where(Skill.tenant_id == context.tenant_id, Skill.key == skill_key)
    ).first()
    if not skill:
        raise NotFound("工具不存在")
    if not isinstance(schema, dict) or not schema:
        raise ValidationError("schema 必须是非空对象")
    row = session.scalars(
        select(ToolSchema).where(
            ToolSchema.tenant_id == context.tenant_id, ToolSchema.skill_key == skill_key
        )
    ).first()
    if row is None:
        row = ToolSchema(
            id=new_id("tsc"), tenant_id=context.tenant_id, skill_key=skill_key
        )
        session.add(row)
    row.schema = _dump(schema)
    row.updated_by = context.user_id or ""
    session.flush()
    audit.log(session, action="skill.register", target=skill_key,
              detail={"schema": True})
    return {"skill_key": skill_key, "schema": schema}


def list_tool_schemas(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(ToolSchema).where(ToolSchema.tenant_id == context.tenant_id)
    )
    return [{"skill_key": row.skill_key, "schema": _load(row.schema, {})} for row in rows]


# ---------------------------------------------------------------- DEV-004

def create_subscription(session: Session, *, key: str, events: list[str],
                        target_url: str, secret_env: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    key = (key or "").strip()
    if not KEY_RE.match(key):
        raise ValidationError("订阅标识不合法")
    picked = [str(item) for item in events or []]
    if not picked:
        raise ValidationError("至少选择一个事件")
    unknown = [item for item in picked if item not in EVENTS]
    if unknown:
        raise ValidationError(f"不支持的事件：{', '.join(unknown)}")
    if not str(target_url or "").startswith(("http://", "https://")):
        raise ValidationError("回调地址必须是 http(s)")
    if secret_env and not ENV_RE.match(secret_env):
        raise ValidationError("签名密钥环境变量名不合法")
    row = session.scalars(
        select(EventSubscription).where(
            EventSubscription.tenant_id == context.tenant_id, EventSubscription.key == key
        )
    ).first()
    if row is None:
        row = EventSubscription(
            id=new_id("esub"), tenant_id=context.tenant_id, key=key,
            target_url=str(target_url)[:400],
        )
        session.add(row)
    row.events = _dump(sorted(set(picked)))
    row.target_url = str(target_url)[:400]
    row.secret_env = secret_env[:120]
    row.enabled = True
    session.flush()
    audit.log(session, action="event.subscription.create", target=key,
              detail={"events": picked})
    return {"key": key, "events": _load(row.events, []), "target_url": row.target_url,
            "secret_present": bool(os.environ.get(secret_env, "")) if secret_env else False}


def list_subscriptions(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(EventSubscription).where(EventSubscription.tenant_id == context.tenant_id)
        .order_by(EventSubscription.key)
    )
    return [{"key": row.key, "events": _load(row.events, []),
             "target_url": row.target_url, "enabled": row.enabled} for row in rows]


# ---------------------------------------------------------------- DEV-005

def run_sandbox(session: Session, *, language: str, code: str) -> dict:
    require_role(session, "member")
    context = require(session)
    code = str(code or "")
    if not code.strip():
        raise ValidationError("请填写要执行的代码")
    language = (language or "python").strip().lower()
    if language not in sandbox_service.LANGUAGES:
        raise ValidationError("语言只能是 python 或 node")

    # 真正执行：引擎不可用时 result.executed=False 并带明原因，不做假成功。
    result = sandbox_service.execute(language, code)
    row = SandboxRun(
        id=new_id("sbx"),
        tenant_id=context.tenant_id,
        language=language,
        code_excerpt=code[:1000],
        status=result.status,
        executed=result.executed,
        reason=(result.reason or "")[:300],
        requested_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(
        session,
        action="sandbox.run",
        target=language,
        status="ok" if result.ok else ("not_started" if not result.executed else "failed"),
        detail={
            "executed": result.executed,
            "run_id": row.id,
            "status": result.status,
            "exit_code": result.exit_code,
            "duration_ms": result.duration_ms,
            "image": result.image,
            # 审计只记长度与脱敏次数，不存脚本文本或完整输出
            "stdout_chars": len(result.stdout),
            "stderr_chars": len(result.stderr),
            "redacted": result.redacted,
            "timed_out": result.timed_out,
        },
    )
    return {"id": row.id, **result.as_dict()}


def sandbox_status(session: Session) -> dict:
    """沙箱引擎状态：界面显示「能不能真跑」，而不是只显示一句配置说明。"""

    require_role(session, "member")
    return sandbox_service.status()


def list_sandbox_runs(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(SandboxRun).where(SandboxRun.tenant_id == context.tenant_id)
        .order_by(SandboxRun.created_at.desc())
    )
    return [{"id": row.id, "language": row.language, "executed": row.executed,
             "status": row.status, "reason": row.reason,
             "at": row.created_at.isoformat()} for row in rows]


# ---------------------------------------------------------------- DEV-006

def create_app(session: Session, *, key: str, name: str = "", description: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    key = (key or "").strip()
    if not KEY_RE.match(key):
        raise ValidationError("应用标识不合法")
    exists = session.scalars(
        select(App).where(App.tenant_id == context.tenant_id, App.key == key)
    ).first()
    if exists:
        raise Conflict("应用标识已存在")
    row = App(
        id=new_id("app"), tenant_id=context.tenant_id, key=key,
        name=str(name or key)[:120], description=str(description or ""),
    )
    session.add(row)
    session.flush()
    return {"id": row.id, "key": row.key, "name": row.name, "status": row.status}


def list_apps(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(App).where(App.tenant_id == context.tenant_id).order_by(App.key)
    )
    return [{"id": row.id, "key": row.key, "name": row.name, "status": row.status}
            for row in rows]


def release_app(session: Session, app_id: str, *, version: str, notes: str = "") -> dict:
    require_role(session, "admin")
    context = require(session)
    app = session.get(App, app_id)
    if not app or app.tenant_id != context.tenant_id:
        raise NotFound("应用不存在")
    if not str(version or "").strip():
        raise ValidationError("请填写版本号")
    exists = session.scalars(
        select(AppRelease).where(
            AppRelease.tenant_id == context.tenant_id,
            AppRelease.app_id == app_id, AppRelease.version == version,
        )
    ).first()
    if exists:
        raise Conflict("该版本已发布")
    row = AppRelease(
        id=new_id("arel"), tenant_id=context.tenant_id, app_id=app_id,
        version=str(version)[:32], notes=str(notes or "")[:600],
    )
    session.add(row)
    app.status = "released"
    session.flush()
    audit.log(session, action="app.release", target=app.key,
              detail={"version": row.version})
    return {"app_id": app_id, "version": row.version, "status": row.status}


def list_app_releases(session: Session, app_id: str) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(AppRelease).where(
            AppRelease.tenant_id == context.tenant_id, AppRelease.app_id == app_id
        ).order_by(AppRelease.created_at.desc())
    )
    return [{"version": row.version, "status": row.status, "notes": row.notes,
             "at": row.created_at.isoformat()} for row in rows]


# ---------------------------------------------------------------- DEV-007

def upsert_developer(session: Session, *, user_id: str, name: str = "",
                     rpm: int = 60, daily_tokens: int = 200000) -> dict:
    require_role(session, "admin")
    context = require(session)
    if rpm < 1:
        raise ValidationError("每分钟请求数至少为 1")
    if daily_tokens < 0:
        raise ValidationError("每日 token 上限不能为负")
    user = session.get(User, user_id)
    if not user or user.tenant_id != context.tenant_id:
        raise NotFound("成员不存在")
    row = session.scalars(
        select(DeveloperAccount).where(
            DeveloperAccount.tenant_id == context.tenant_id,
            DeveloperAccount.user_id == user_id,
        )
    ).first()
    if row is None:
        row = DeveloperAccount(
            id=new_id("dev"), tenant_id=context.tenant_id, user_id=user_id
        )
        session.add(row)
    row.name = str(name or user.email)[:64]
    row.rpm = rpm
    row.daily_tokens = daily_tokens
    session.flush()
    audit.log(session, action="developer.quota.update", target=user_id,
              detail={"rpm": rpm, "daily_tokens": daily_tokens})
    return {"user_id": user_id, "name": row.name, "rpm": rpm,
            "daily_tokens": daily_tokens, "status": row.status}


def list_developers(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(DeveloperAccount).where(DeveloperAccount.tenant_id == context.tenant_id)
        .order_by(DeveloperAccount.name)
    )
    return [{"user_id": row.user_id, "name": row.name, "rpm": row.rpm,
             "daily_tokens": row.daily_tokens, "status": row.status} for row in rows]
