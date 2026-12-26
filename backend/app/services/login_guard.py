"""登录防爆破：按账号与来源 IP 两个维度计数并临时锁定。

为什么两个维度都要有：

- 只按账号：攻击者换着邮箱撞库（一个密码试一万个账号），每个账号都没到阈值；
- 只按 IP：分布式来源可以绕过，而且会误伤同一出口后的整栋办公楼。

两个维度都记，任一维度达到阈值就返回 429：

- 账号维度计数**对不存在的账号同样累加**。否则「能锁定」本身就是账号存在的信号，
  攻击者可以用它做账号枚举；对未知账号一起计数，响应就没有差异。
- IP 维度阈值故意放宽（默认 30 次/15 分钟），只在明显的批量尝试时触发，
  避免共享出口的正常用户被个别同事的错口令连累。

计数落库而不是放进程内存：后端可能多副本，进程内字典会让「每个副本各锁 5 次」，
实际阈值被副本数放大。表只存账号哈希与 IP，不含口令。
"""

from __future__ import annotations

import hashlib
import time

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import RateLimited
from app.core.security import new_id
from app.models.login_attempt import LoginAttempt

ACCOUNT = "account"
IP = "ip"


def account_subject(email: str) -> str:
    """账号只以哈希形式落库：这张表是按「谁被尝试过」聚合的，不必存明文邮箱。"""

    normalized = str(email or "").strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:40]


def client_ip(request) -> str:  # noqa: ANN001 - 避免在服务层依赖 Starlette 类型
    """取真实来源地址。

    部署里只有 nginx 暴露在外，它用 `proxy_set_header X-Real-IP $remote_addr`
    覆盖该头，客户端无法伪造；直连后端时退回 socket 地址。
    """

    for header in ("x-real-ip", "x-forwarded-for"):
        raw = str(request.headers.get(header) or "").strip()
        if raw:
            # X-Forwarded-For 可能是「客户端, 代理1, 代理2」，取第一段
            return raw.split(",")[0].strip()[:64]
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "unknown")[:64]


def _row(session: Session, scope: str, subject: str) -> LoginAttempt | None:
    return session.scalars(
        select(LoginAttempt).where(LoginAttempt.scope == scope, LoginAttempt.subject == subject)
    ).first()


def _limits() -> tuple[int, int, int, int]:
    settings = get_settings()
    return (
        max(1, settings.login_max_failures),
        max(1, settings.login_ip_max_failures),
        max(1, settings.login_window_seconds),
        max(1, settings.login_lock_seconds),
    )


def ensure_not_locked(session: Session, *, email: str, ip: str) -> None:
    """在任何口令校验之前调用：已锁定时直接 429，连密码哈希都不算。"""

    now = int(time.time())
    for scope, subject in ((ACCOUNT, account_subject(email)), (IP, ip)):
        row = _row(session, scope, subject)
        if row and int(row.locked_until or 0) > now:
            retry_after = int(row.locked_until) - now
            raise RateLimited(
                f"登录尝试过于频繁，请在 {retry_after} 秒后重试",
                retry_after=retry_after,
                detail={"scope": scope},
            )


def _bump(session: Session, scope: str, subject: str, limit: int, window: int, lock: int) -> bool:
    """失败 +1，返回本次是否触发锁定。调用方负责提交。"""

    now = int(time.time())
    row = _row(session, scope, subject)
    if row is None:
        row = LoginAttempt(
            id=new_id("lgn"),
            scope=scope,
            subject=subject,
            failures=0,
            window_started_at=now,
            locked_until=0,
            updated_at=now,
        )
        # 用保存点而不是整段回滚：并发冲突时只撤销这次插入，
        # 不让「账号维度刚累加的那一次」跟着丢掉。
        nested = session.begin_nested()
        try:
            session.add(row)
            session.flush()
            nested.commit()
        except IntegrityError:
            # 并发下另一个请求刚插入了同一 (scope, subject)：退回读取再累加。
            nested.rollback()
            row = _row(session, scope, subject)
            if row is None:  # 极端情况：插入失败且读不到，直接放弃计数，不阻断登录
                return False
    if int(row.locked_until or 0) > now:
        return True
    if now - int(row.window_started_at or 0) > window:
        row.failures = 0
        row.window_started_at = now
        row.locked_until = 0
    row.failures = int(row.failures or 0) + 1
    row.updated_at = now
    locked = False
    if row.failures >= limit:
        row.locked_until = now + lock
        locked = True
    session.flush()
    return locked


def record_failure(session: Session, *, email: str, ip: str) -> bool:
    """记录一次失败；返回是否已锁定。调用方必须在抛出前 commit。"""

    account_limit, ip_limit, window, lock = _limits()
    locked_account = _bump(session, ACCOUNT, account_subject(email), account_limit, window, lock)
    locked_ip = _bump(session, IP, ip, ip_limit, window, lock)
    return locked_account or locked_ip


def clear_account(session: Session, *, email: str) -> None:
    """登录成功后清掉该账号的失败计数。

    只清账号维度、不清 IP：否则攻击者只要手上有一个合法账号，
    每次撞几次库再用自己的账号登录一次，就能把 IP 计数一直归零。
    """

    row = _row(session, ACCOUNT, account_subject(email))
    if row is not None:
        row.failures = 0
        row.locked_until = 0
        row.window_started_at = int(time.time())
        session.flush()


def recent_attempts(session: Session, *, limit: int = 50, scope: str = "") -> list[dict]:
    """平台运营视角的失败尝试清单（只读）。

    为什么需要它：SaaS 多租户下，未注册邮箱的尝试无法归属到任何租户，
    租户审计里必然查不到。这类记录只在 login_attempts 里（账号哈希 + IP），
    没有读出口的话，「撞库是否正在发生」在任何界面都不可见。

    返回的账号是哈希，不是邮箱：运营需要判断「同一个指纹被反复试」，
    不需要知道对方输入的是谁的地址。
    """

    stmt = select(LoginAttempt)
    if scope:
        stmt = stmt.where(LoginAttempt.scope == scope)
    rows = session.scalars(stmt.order_by(LoginAttempt.updated_at.desc()).limit(max(1, min(500, limit))))
    now = int(time.time())
    return [
        {
            "scope": row.scope,
            "subject": row.subject,
            "failures": int(row.failures or 0),
            "locked": int(row.locked_until or 0) > now,
            "locked_until": int(row.locked_until or 0),
            "updated_at": int(row.updated_at or 0),
        }
        for row in rows
    ]
