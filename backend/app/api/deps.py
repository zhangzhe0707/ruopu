"""FastAPI 依赖：数据库会话、鉴权与租户上下文。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, Unauthorized
from app.core.tenant_context import PLATFORM_OPERATOR_ROLE, TenantContext, attach, detach
from app.core.db import get_db
from app.models.tenant import Tenant, User
from app.services import auth as auth_service
from app.services.platform_ops import OPS_TENANT_SLUG


def db_session(request: Request) -> Iterator[Session]:
    """数据库会话依赖：把请求方法交给可用性闸门——写请求不走成功缓存。"""

    yield from get_db(request.method)


@dataclass
class Principal:
    context: TenantContext
    tenant: Tenant
    user: User

    @property
    def tenant_id(self) -> str:
        return self.context.tenant_id

    @property
    def role(self) -> str:
        return self.context.role


def _extract_credentials(authorization: str | None, x_api_key: str | None) -> tuple[str, str]:
    if authorization:
        scheme, _, value = authorization.partition(" ")
        scheme = scheme.strip().lower()
        if scheme == "bearer" and value.strip():
            return "token", value.strip()
        if scheme == "apikey" and value.strip():
            return "api_key", value.strip()
    if x_api_key:
        return "api_key", x_api_key.strip()
    raise Unauthorized("缺少访问凭据")


class _PrincipalDependency:
    """鉴权依赖：解析凭据并在请求生命周期内建立租户上下文。"""

    def __call__(
        self,
        session: Session = Depends(db_session),
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> Iterator[Principal]:
        kind, credential = _extract_credentials(authorization, x_api_key)
        if kind == "api_key":
            ctx, tenant, user = auth_service.principal_from_api_key(session, credential)
        else:
            ctx, tenant, user = auth_service.principal_from_token(session, credential)
        attach(session, ctx)
        try:
            yield Principal(context=ctx, tenant=tenant, user=user)
        finally:
            detach(session)


current_principal = _PrincipalDependency()


class _OptionalPrincipalDependency:
    """匿名可用的鉴权依赖：有凭据就解析，没有就放行（由调用方自己判断）。

    SSO 登录天然是「未登录」场景——用户还没有令牌，却要通过 IdP 换一个。
    这类入口必须能匿名到达，否则所谓的 SSO 只是「已登录后再认证一次」。
    """

    def __call__(
        self,
        session: Session = Depends(db_session),
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> Iterator[Principal | None]:
        if not authorization and not x_api_key:
            yield None
            return
        kind, credential = _extract_credentials(authorization, x_api_key)
        if kind == "api_key":
            ctx, tenant, user = auth_service.principal_from_api_key(session, credential)
        else:
            ctx, tenant, user = auth_service.principal_from_token(session, credential)
        attach(session, ctx)
        try:
            yield Principal(context=ctx, tenant=tenant, user=user)
        finally:
            detach(session)


optional_principal = _OptionalPrincipalDependency()


def require_platform_operator(principal: Principal = Depends(current_principal)) -> Principal:
    """跨租户运营接口的专用依赖：同时校验角色与运维租户。

    只校验角色不够——任何租户的管理员若被误设为该角色，仍不应获得跨租户视野；
    因此再校验归属租户必须是内部运维租户。
    """

    if principal.role != PLATFORM_OPERATOR_ROLE:
        raise Forbidden("需要平台运营角色")
    if principal.tenant.slug != OPS_TENANT_SLUG:
        raise Forbidden("运营接口仅限内部运维租户使用")
    return principal
