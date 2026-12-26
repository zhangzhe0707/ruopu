"""时间约定：内部一律 UTC。

历史坑：项目里曾用 `datetime.now(timezone.utc).replace(tzinfo=None)` 得到
「朴素 UTC」。这在 SQLite 上成立（存的就是墙钟），但在 PostgreSQL 的
`timestamptz` 上会被当成本地时间——只要数据库服务器时区不是 UTC，写入就会
整体偏移一个时区，而比较、窗口、过期判定全部静默错位。

因此：数据库连接强制会话时区 UTC（见 core/db.py），读写仍用朴素 UTC 保持
既有约定；API 输出统一用 `iso_utc`，让同一字段在两种数据库上渲染一致。
"""

from __future__ import annotations

from datetime import datetime, timezone


def utcnow() -> datetime:
    """当前 UTC 时间（带时区）。写库前如需朴素值，用 `to_naive_utc`。"""

    return datetime.now(timezone.utc)


def to_naive_utc(value: datetime | None) -> datetime | None:
    """统一成朴素 UTC：带时区的换算到 UTC 再去掉时区，朴素的视为已是 UTC。"""

    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def iso_utc(value: datetime | None) -> str | None:
    """渲染成带 +00:00 偏移的 ISO 8601，保证同一字段在 SQLite 与 PostgreSQL 上一致。"""

    naive = to_naive_utc(value)
    if naive is None:
        return None
    return naive.replace(tzinfo=timezone.utc).isoformat()
