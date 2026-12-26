"""租户上下文：所有业务查询的唯一租户来源。

上下文绑定在 SQLAlchemy Session 上（session.info），而不是 ContextVar：
FastAPI 的同步依赖在线程池执行，ContextVar 无法跨线程传递，绑定 Session
才能保证「鉴权依赖写入、业务查询读取」落在同一个对象上。

业务仓储一律通过本模块读取租户，不接受调用方传入 tenant_id；缺失上下文时
直接抛错，从而在测试中暴露任何绕过过滤的写法。
"""

from __future__ import annotations

import functools
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.core.errors import Forbidden

# platform_operator 是平台侧身份，层级低于 member：它只用于跨租户运营接口，
# 不因层级而获得任何租户内权限（租户接口要求 member 及以上，运营员天然不满足）。
PLATFORM_OPERATOR_ROLE = "platform_operator"
ROLE_ORDER = {PLATFORM_OPERATOR_ROLE: 0, "member": 1, "admin": 2, "owner": 3}
INFO_KEY = "ruopu.tenant_context"
# 显式跨租户标记：只有「租户尚未知」（注册、登录查账号、API Key 解析）
# 与「本就需要跨租户」（运营台、启动对账）两类路径允许设置。
BYPASS_KEY = "ruopu.rls_bypass"


@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    user_id: str | None = None
    role: str = "member"
    via: str = "token"

    def has_role(self, minimum: str) -> bool:
        return ROLE_ORDER.get(self.role, 0) >= ROLE_ORDER.get(minimum, 99)


def attach(session: Any, context: TenantContext) -> TenantContext:
    session.info[INFO_KEY] = context
    _sync_rls(session)
    return context


def detach(session: Any) -> None:
    # 解绑前先把待写入的数据 flush 掉。
    # 否则「在 bound 里 add、在 bound 外 commit」会在没有任何租户的情况下执行
    # INSERT，被策略拒绝，而报错位置离真正的起因很远（这类写法在测试与
    # 脚本里很常见）。flush 失败会照常抛出，不会被吞掉。
    if session.info.get(INFO_KEY) is not None:
        try:
            _flush_pending(session)
        finally:
            session.info.pop(INFO_KEY, None)
    # 解绑后立刻把库里的租户置空：同一个事务里后续语句会失败闭，
    # 而不是继续沿用刚才那个租户的身份。
    _sync_rls(session)


def _flush_pending(session: Any) -> None:
    from app.core import db as db_module

    if not db_module.rls_enabled():
        return
    if not getattr(session, "is_active", False):
        return
    pending = getattr(session, "new", None) or getattr(session, "dirty", None) or getattr(session, "deleted", None)
    if pending:
        session.flush()


def _sync_rls(session: Any) -> None:
    """把当前上下文同步到数据库事务（仅 PostgreSQL + RLS 开启时有动作）。"""

    from app.core import db as db_module

    db_module.apply_rls_context(session)


def current(session: Any) -> TenantContext | None:
    return session.info.get(INFO_KEY)


def require(session: Any) -> TenantContext:
    ctx = session.info.get(INFO_KEY)
    if ctx is None:
        raise RuntimeError("缺少租户上下文：业务查询必须在绑定租户的会话内执行")
    return ctx


def tenant_id(session: Any) -> str:
    return require(session).tenant_id


def require_role(session: Any, minimum: str) -> TenantContext:
    ctx = require(session)
    if not ctx.has_role(minimum):
        raise Forbidden(f"需要 {minimum} 及以上角色")
    return ctx


@contextmanager
def bound(session: Any, context: TenantContext, *, bypass: bool = False):
    """临时绑定租户上下文。

    支持嵌套：退出时恢复进入前的上下文，而不是一律清空。嵌套场景真实存在
    （登录失败审计要在已绑定的请求内切到占位租户），清空外层会让后续语句
    在「无租户」状态下执行——开启 RLS 后那就是读不到任何数据。
    """

    previous_context = current(session)
    previous = session.info.get(BYPASS_KEY)
    if bypass:
        session.info[BYPASS_KEY] = True
    attach(session, context)
    try:
        yield context
    finally:
        if previous_context is None:
            detach(session)
        else:
            attach(session, previous_context)
        if bypass:
            if previous is None:
                session.info.pop(BYPASS_KEY, None)
            else:
                session.info[BYPASS_KEY] = previous
            _sync_rls(session)


@contextmanager
def system_scope(session: Any, reason: str = "system"):
    """显式跨租户作用域。

    用途只有两类：租户尚未确定的身份解析，以及本来就跨租户的运营/对账。
    业务查询不得使用——它绕过的正是租户隔离，滥用等于把 RLS 关掉。
    `reason` 只用于排查，不落库、不打日志（避免把敏感上下文写进日志）。
    """

    previous = session.info.get(BYPASS_KEY)
    session.info[BYPASS_KEY] = True
    _sync_rls(session)
    try:
        yield session
    finally:
        if previous is None:
            session.info.pop(BYPASS_KEY, None)
        else:
            session.info[BYPASS_KEY] = previous
        _sync_rls(session)


def in_system_scope(session: Any) -> bool:
    return bool(session.info.get(BYPASS_KEY))


def cross_tenant(func):
    """标记「整个函数都需要跨租户」的入口。

    用在注册开通、平台运营台、启动对账这类天生跨租户的服务函数上。
    装饰器名字出现在函数定义处，评审时能一眼看到哪些路径绕过了隔离；
    比在函数体里藏一个 `system_scope` 更难漏看。

    约定：第一个位置参数是 Session。
    """

    @functools.wraps(func)
    def wrapper(session, *args, **kwargs):
        with system_scope(session, func.__name__):
            return func(session, *args, **kwargs)

    return wrapper
