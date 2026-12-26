"""运行时地址解析：共享池 / 专属实例 / 回落。

一个租户实际打到哪个运行时，只由这个函数说了算。agent_client 的回合调用与
健康检查都走它，避免「某处读常量、某处读配置」的不一致。

三种来源：
  shared    —— 普通租户，使用 RUNTIME_URL
  dedicated —— 租户标记独享且配置了专属地址
  fallback  —— 租户标记独享但没配专属地址，实际仍在共享池（必须显式告知）
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.tenant import Tenant

FALLBACK_NOTE = "该租户标记为独享但未配置专属实例，已回落共享池"
DEDICATED_NOTE = "该租户使用专属运行时实例"


@dataclass(frozen=True)
class RuntimeEndpoint:
    url: str
    source: str
    tenant_id: str
    is_dedicated: bool
    dedicated_configured: bool
    note: str = ""
    # 共享池分片：多副本时按租户哈希固定到某一片，保证同一租户的回合总落在同一进程
    # （进程内的并发闸门与会话缓存都是按进程的，轮询会让它们失效）。
    shard: int = 0
    shard_count: int = 0

    def public(self) -> dict:
        """对外只披露来源与提示，不回显内网地址。"""

        return {
            "source": self.source,
            "is_dedicated": self.is_dedicated,
            "dedicated_configured": self.dedicated_configured,
            "note": self.note,
            "shard": self.shard,
            "shard_count": self.shard_count,
        }


def _shard_for(settings, tenant_id: str) -> tuple[str, str, int, int]:
    """按租户哈希在共享池里选一片。

    用 sha256 而不是内置 hash()：后者在每个进程里加随机盐，重启/多进程之间不稳定，
    会让同一租户在两次请求间漂到不同的片。
    """

    urls = list(getattr(settings, "runtime_shard_urls", []) or [])
    base = str(settings.runtime_url or "").rstrip("/")
    if not urls:
        return base, "", 0, 0
    if len(urls) == 1:
        return urls[0], "", 0, 1
    digest = hashlib.sha256((tenant_id or "anonymous").encode("utf-8")).hexdigest()
    index = int(digest[:8], 16) % len(urls)
    return urls[index], f"共享池第 {index + 1}/{len(urls)} 片（按租户哈希亲和）", index, len(urls)


def resolve_runtime_endpoint(session: Session, *, tenant_id: str | None = None) -> RuntimeEndpoint:
    settings = get_settings()
    shared, shard_note, shard_index, shard_count = _shard_for(settings, str(tenant_id or ""))
    dedicated_map = settings.runtime_dedicated_urls or {}
    resolved_id = str(tenant_id or "").strip()

    tenant = session.get(Tenant, resolved_id) if resolved_id else None
    if tenant is None:
        # 内部调用或租户已不存在：按共享池处理，不猜专属
        return RuntimeEndpoint(
            url=shared,
            source="shared",
            tenant_id=resolved_id,
            is_dedicated=False,
            dedicated_configured=False,
            note=shard_note,
            shard=shard_index,
            shard_count=shard_count,
        )

    is_dedicated = bool(tenant.is_dedicated)
    dedicated_url = str(dedicated_map.get(resolved_id) or "").rstrip("/")

    if is_dedicated and dedicated_url:
        return RuntimeEndpoint(
            url=dedicated_url,
            source="dedicated",
            tenant_id=resolved_id,
            is_dedicated=True,
            dedicated_configured=True,
            note=DEDICATED_NOTE,
            shard=0,
            shard_count=shard_count,
        )
    if is_dedicated:
        return RuntimeEndpoint(
            url=shared,
            source="fallback",
            tenant_id=resolved_id,
            is_dedicated=True,
            dedicated_configured=False,
            note=FALLBACK_NOTE + (f"；{shard_note}" if shard_note else ""),
            shard=shard_index,
            shard_count=shard_count,
        )
    return RuntimeEndpoint(
        url=shared,
        source="shared",
        tenant_id=resolved_id,
        is_dedicated=False,
        dedicated_configured=bool(dedicated_url),
        note=shard_note,
        shard=shard_index,
        shard_count=shard_count,
    )


def endpoint_for_session(session: Session) -> RuntimeEndpoint:
    """按当前请求的租户上下文解析；无上下文时按共享池返回。"""

    from app.core.tenant_context import current

    context = current(session)
    return resolve_runtime_endpoint(session, tenant_id=context.tenant_id if context else None)
