"""鉴权与账号服务：注册开通、登录、API Key、私有化引导。"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, Unauthorized, ValidationError
from app.core.passwords import validate_password
from app.core.security import hash_password, new_id, sign_token, verify_password, verify_token
from app.core.tenant_context import TenantContext, bound, require, system_scope, tenant_id
from app.models.tenant import ApiKey, Tenant, User
from app.repositories import api_keys as api_keys_repo
from app.repositories import tenants as tenants_repo
from app.repositories import users as users_repo

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
ROLES = {"owner", "admin", "member"}


def _normalize_email(email: str) -> str:
    value = str(email or "").strip().lower()
    if not EMAIL_RE.match(value):
        raise ValidationError("邮箱格式不正确")
    return value


def _check_password(password: str) -> str:
    """注册 / 引导初始化同样走统一口令策略（与成员创建共用一份规则）。"""

    return validate_password(password)


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")
    if not base:
        base = "tenant"
    base = base[:48]
    candidate = base
    index = 1
    while True:
        exists = None
        if candidate:
            exists = None
        yield_candidate = candidate
        candidate = f"{base}-{index}"
        index += 1
        yield yield_candidate  # pragma: no cover - 由调用方 next() 使用


def _unique_slug(session: Session, desired: str | None, tenant_name: str) -> str:
    if desired:
        slug = desired.strip().lower()
        if not SLUG_RE.match(slug):
            raise ValidationError("租户标识只能是小写字母、数字与短横线，长度 2-63")
        if tenants_repo.get_by_slug(session, slug):
            raise Conflict("租户标识已被占用")
        return slug
    base = re.sub(r"[^a-z0-9]+", "-", tenant_name.strip().lower()).strip("-")[:40] or "tenant"
    candidate, index = base, 1
    while tenants_repo.get_by_slug(session, candidate):
        candidate = f"{base}-{index}"
        index += 1
    return candidate


def registration_allowed() -> tuple[bool, str]:
    """返回 (是否允许自助注册, 拒绝原因)。"""

    settings = get_settings()
    if settings.sales_mode == "private":
        return False, "私有化部署已关闭自助注册，请联系管理员开通账号"
    return True, ""


def create_tenant_with_owner(
    session: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    tenant_name: str,
    tenant_slug: str | None = None,
    role: str = "owner",
) -> tuple[Tenant, User]:
    """建租户 + 首个账号。

    这一步天然跨租户：要检查 slug 是否被别的租户占用，还要插入一行新租户。
    开启行级安全后必须显式声明系统作用域，否则 `_unique_slug` 会读不到
    任何租户、插入也会被策略拒绝。
    """

    with system_scope(session, "signup"):
        return _create_tenant_with_owner(
            session,
            email=email,
            password=password,
            display_name=display_name,
            tenant_name=tenant_name,
            tenant_slug=tenant_slug,
            role=role,
        )


def _create_tenant_with_owner(
    session: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    tenant_name: str,
    tenant_slug: str | None,
    role: str,
) -> tuple[Tenant, User]:
    settings = get_settings()
    email = _normalize_email(email)
    _check_password(password)
    if not str(tenant_name or "").strip():
        raise ValidationError("租户名称不能为空")

    slug = _unique_slug(session, tenant_slug, tenant_name)
    tenant = Tenant(
        id=new_id("ten"),
        slug=slug,
        name=tenant_name.strip()[:160],
        plan="standard",
        status="active",
        seat_limit=20,
        monthly_token_limit=settings.default_monthly_token_limit,
        rpm_limit=settings.default_rpm_limit,
    )
    session.add(tenant)
    session.flush()

    with bound(session, TenantContext(tenant_id=tenant.id, role=role, via="signup")):
        if users_repo.get_by_email(session, email):
            raise Conflict("该邮箱已存在")
        digest, salt = hash_password(password)
        user = User(
            id=new_id("usr"),
            tenant_id=tenant.id,
            email=email,
            display_name=(display_name or email.split("@")[0])[:120],
            password_hash=digest,
            password_salt=salt,
            role=role,
            status="active",
        )
        users_repo.add(session, user)
    return tenant, user


def register(session: Session, payload: dict) -> tuple[Tenant, User]:
    allowed, reason = registration_allowed()
    if not allowed:
        raise Forbidden(reason)
    return create_tenant_with_owner(
        session,
        email=payload.get("email", ""),
        password=payload.get("password", ""),
        display_name=payload.get("display_name", ""),
        tenant_name=payload.get("tenant_name", ""),
        tenant_slug=payload.get("tenant_slug"),
    )


def bootstrap_private(session: Session, payload: dict) -> tuple[Tenant, User]:
    """private 模式首次初始化：仅当系统内没有任何用户时可用。"""

    settings = get_settings()
    if settings.sales_mode != "private":
        raise Forbidden("仅私有化模式需要引导初始化")
    with system_scope(session, "bootstrap_probe"):
        total = int(session.scalar(select(func.count()).select_from(User)) or 0)
    if total > 0:
        raise Forbidden("系统已完成初始化，禁止再次引导")
    tenant, user = create_tenant_with_owner(
        session,
        email=payload.get("email", ""),
        password=payload.get("password", ""),
        display_name=payload.get("display_name", ""),
        tenant_name=payload.get("tenant_name", "Ruopu"),
        tenant_slug=payload.get("tenant_slug") or "default",
    )
    return tenant, user


def find_login_tenant(session: Session, email: str) -> tuple[Tenant, User] | None:
    """跨租户按邮箱定位账号（仅在登录这种无上下文场景使用）。"""

    normalized = _normalize_email(email)
    with system_scope(session, "login_lookup"):
        rows = session.execute(
            select(User, Tenant).join(Tenant, Tenant.id == User.tenant_id).where(User.email == normalized)
        ).all()
    if not rows:
        return None
    if len(rows) > 1:
        settings = get_settings()
        if settings.sales_mode == "private":
            raise Conflict("邮箱在多个租户中存在，请联系管理员")
        raise Conflict("该邮箱在多个租户下注册，请使用租户专属入口登录")
    user, tenant = rows[0]
    return tenant, user


def login(
    session: Session, email: str, password: str, *, client_ip: str = ""
) -> tuple[str, int, Tenant, User]:
    from app.services import login_guard

    # 先看锁定状态再做任何数据库查找与口令哈希：
    # 已锁定就不该继续消耗 CPU，也不该因为「查得快/慢」泄露账号是否存在。
    login_guard.ensure_not_locked(session, email=email, ip=client_ip)

    found = find_login_tenant(session, email)
    if not found:
        # 不存在的账号也计入同一套阈值：否则「能被锁定」本身就是账号存在的信号。
        locked = login_guard.record_failure(session, email=email, ip=client_ip)
        session.commit()
        # 私有化部署只有一个租户，未注册的邮箱尝试也只可能冲着它来：
        # 这种情形必须落进该租户的审计，否则「按不存在的账号撞库」在审计页
        # 完全不可见（系统测试 DEF-03 正是这样发现的）。SaaS 多租户下无法
        # 判断意图归属，只记 login_attempts（哈希 + IP），不向任何租户泄露
        # 「谁试过哪些邮箱」。
        sole = _sole_tenant_id(session)
        if sole:
            _audit_login_failure(
                session,
                email,
                reason="账号不存在",
                tenant_id=sole,
                source_ip=client_ip,
                locked=locked,
            )
        raise Unauthorized("邮箱或密码不正确")
    tenant, user = found
    # 账号已定位：从这一刻起按该租户的身份写库（登录时间、审计）。
    # 之前是跨租户查找，之后不应再有任何跨租户读写。
    with bound(session, TenantContext(tenant_id=tenant.id, user_id=user.id, role=user.role, via="login")):
        if tenant.status != "active":
            locked = login_guard.record_failure(session, email=email, ip=client_ip)
            session.commit()
            _audit_login_failure(
                session, email, reason="租户已停用", tenant_id=tenant.id, user_id=user.id,
                source_ip=client_ip, locked=locked,
            )
            raise Forbidden("租户已停用，请联系平台运营")
        if user.status != "active":
            locked = login_guard.record_failure(session, email=email, ip=client_ip)
            session.commit()
            _audit_login_failure(
                session, email, reason="账号已停用", tenant_id=tenant.id, user_id=user.id,
                source_ip=client_ip, locked=locked,
            )
            raise Forbidden("账号已被停用")
        if not verify_password(password, user.password_hash, user.password_salt):
            locked = login_guard.record_failure(session, email=email, ip=client_ip)
            session.commit()
            # 密码错误必须留痕：系统测试正是靠租户审计发现「已知账号被爆破」，
            # 之前这条路径只在账号不存在时写审计，已有账号的错误尝试查不到。
            _audit_login_failure(
                session, email, reason="密码错误", tenant_id=tenant.id, user_id=user.id,
                source_ip=client_ip, locked=locked,
            )
            raise Unauthorized("邮箱或密码不正确")

        login_guard.clear_account(session, email=email)
        user.last_login_at = datetime.now(timezone.utc)
        settings = get_settings()
        token, expires_at = sign_token(
            {"sub": user.id, "tid": tenant.id, "role": user.role, "email": user.email},
            settings.jwt_secret,
            settings.token_ttl_seconds,
        )
        session.flush()
        from app.services import audit as audit_service

        audit_service.log(session, action="auth.login", target=user.email, status="ok", detail={"via": "password"})
    return token, expires_at, tenant, user


def _audit_login_failure(
    session: Session,
    email: str,
    *,
    reason: str,
    tenant_id: str,
    user_id: str | None = None,
    source_ip: str = "",
    locked: bool = False,
) -> None:
    """登录失败也留痕，并吞掉一切异常（审计失败不得掩盖原始认证失败）。

    写进**该账号所属租户**：只有这样，租户管理员在审计页才能看到针对
    自己成员的爆破尝试。审计行带来源地址，便于区分「一个人输错」与
    「一个出口在批量尝试」；本次尝试触发锁定时把 locked 写进详情，
    这样「锁定」这个事实本身在审计里也有时间点，而不是只能靠 429 的
    一次性响应去猜。
    """

    from app.services import audit as audit_service

    try:
        with bound(
            session,
            TenantContext(tenant_id=tenant_id, user_id=user_id, role="member", via="login"),
        ):
            audit_service.log(
                session,
                action="auth.login",
                target=str(email)[:120],
                status="failed",
                detail={
                    "reason": reason,
                    "via": "password",
                    "source_ip": source_ip or "unknown",
                    **({"locked": True} if locked else {}),
                },
            )
            session.commit()
    except Exception:  # noqa: BLE001 - 审计失败不得掩盖原始认证失败
        session.rollback()


def _sole_tenant_id(session: Session) -> str | None:
    """私有化部署的归属租户 id；SaaS 下返回 None。

    只在「登录失败且账号不存在」这条路径上使用：私有化实例里所有登录尝试
    都指向同一个业务租户，把未注册邮箱的尝试记到它名下不会泄露跨租户信息，
    却能让管理员在审计里看到撞库。

    定位顺序：
    1. `PRIVATE_OWNER_EMAIL`（部署脚本引导首个管理员时写入）反查所属租户——
       这是唯一可靠的锚点；仅凭「库里只有一个租户」在从 SaaS 转私有化的库上
       不成立（历史租户还在，实测 8 个）。
    2. 没有锚点时退回「恰好一个租户」。
    3. 都不成立就放弃：宁可不记进某个租户，也不要把 A 的尝试写进 B。
    """

    settings = get_settings()
    if settings.sales_mode != "private":
        return None
    with system_scope(session, "login_audit_private_tenant"):
        anchor = settings.private_owner_email
        if anchor:
            row = session.execute(
                select(User.tenant_id).where(User.email == anchor).limit(1)
            ).scalar_one_or_none()
            if row:
                return row
        rows = list(session.scalars(select(Tenant.id).limit(2)))
    return rows[0] if len(rows) == 1 else None


def principal_from_token(session: Session, token: str) -> tuple[TenantContext, Tenant, User]:
    settings = get_settings()
    try:
        body = verify_token(token, settings.jwt_secret)
    except ValueError as exc:
        raise Unauthorized(str(exc)) from exc

    tenant_id = str(body.get("tid") or "")
    user_id = str(body.get("sub") or "")
    # 令牌签名已验证，其中的 tid 可作为行级安全的租户来源：先按它绑定，
    # 再读租户与用户。这样即使有人拿别的租户的 sub，也会因为读不到该用户
    # 而判为不可用——隔离由数据库兜住，不只靠代码里的归属判断。
    with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role=str(body.get("role") or "member"))):
        tenant = tenants_repo.get_by_id(session, tenant_id)
        if not tenant or tenant.status != "active":
            raise Forbidden("租户已停用，请联系平台运营")
        user = users_repo.get(session, user_id)
    if not user or user.status != "active":
        raise Unauthorized("账号不可用")
    ctx = TenantContext(tenant_id=tenant_id, user_id=user.id, role=user.role, via="token")
    return ctx, tenant, user


def issue_api_key(session: Session, *, user_id: str, name: str) -> tuple[ApiKey, str]:
    context = require(session)
    raw_prefix = new_id("")[:8]
    plaintext = f"lk_{raw_prefix}_{new_id('')[:32]}"
    digest, salt = hash_password(plaintext)
    key = ApiKey(
        id=new_id("key"),
        tenant_id=context.tenant_id,
        user_id=str(user_id),
        name=(name or "默认密钥")[:120],
        prefix=raw_prefix,
        key_hash=digest,
        key_salt=salt,
    )
    api_keys_repo.add(session, key)
    return key, plaintext


def principal_from_api_key(session: Session, plaintext: str) -> tuple[TenantContext, Tenant, User]:
    parts = str(plaintext or "").split("_")
    if len(parts) < 3 or parts[0] != "lk":
        raise Unauthorized("API Key 格式不正确")
    prefix = parts[1]
    # 密钥本身是全局唯一的，解析前不知道属于哪个租户：这一步必须显式跨租户。
    # 校验通过后立刻收敛到该密钥自己的租户，后续不再跨租户。
    with system_scope(session, "api_key_lookup"):
        key = api_keys_repo.get_by_prefix(session, prefix)
        if not key or not verify_password(plaintext, key.key_hash, key.key_salt):
            raise Unauthorized("API Key 无效")
        tenant = tenants_repo.get_by_id(session, key.tenant_id)
        if not tenant or tenant.status != "active":
            raise Forbidden("租户已停用，请联系平台运营")
    with bound(session, TenantContext(tenant_id=key.tenant_id, user_id=key.user_id, role="member", via="api_key")):
        user = users_repo.get(session, key.user_id)
        if not user or user.status != "active":
            raise Unauthorized("账号不可用")
        # 最后使用时间也在这个租户作用域内写：解绑之后再 flush 会被策略拒绝
        key.last_used_at = datetime.now(timezone.utc)
        session.flush()
    return TenantContext(tenant_id=key.tenant_id, user_id=user.id, role=user.role, via="api_key"), tenant, user
