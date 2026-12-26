"""极简 cron 解析与下次执行时间计算（标准 5 段：分 时 日 月 周）。

支持 ``*``、``*/n``、``a-b``、``a,b,c`` 与组合；周字段 0/7 都表示周日。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.errors import ValidationError

FIELDS = [
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day", 1, 31),
    ("month", 1, 12),
    ("weekday", 0, 6),
]


def _parse_field(token: str, low: int, high: int, name: str) -> set[int]:
    values: set[int] = set()
    for part in str(token or "").split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            part, _, step_text = part.partition("/")
            try:
                step = int(step_text)
            except ValueError as exc:
                raise ValidationError(f"cron {name} 步长不合法：{token}") from exc
            if step <= 0:
                raise ValidationError(f"cron {name} 步长必须大于 0")
        if part in {"*", ""}:
            start, end = low, high
        elif "-" in part:
            start_text, _, end_text = part.partition("-")
            try:
                start, end = int(start_text), int(end_text)
            except ValueError as exc:
                raise ValidationError(f"cron {name} 区间不合法：{token}") from exc
        else:
            try:
                start = end = int(part)
            except ValueError as exc:
                raise ValidationError(f"cron {name} 数值不合法：{token}") from exc
        if start < low or end > high or start > end:
            raise ValidationError(f"cron {name} 超出范围 {low}-{high}：{token}")
        values.update(range(start, end + 1, step))
    if not values:
        raise ValidationError(f"cron {name} 为空：{token}")
    return values


def parse(expression: str) -> dict[str, set[int]]:
    parts = str(expression or "").split()
    if len(parts) != 5:
        raise ValidationError("cron 需要 5 段：分 时 日 月 周")
    parsed: dict[str, set[int]] = {}
    for token, (name, low, high) in zip(parts, FIELDS):
        values = _parse_field(token, low, high, name)
        if name == "weekday":
            values = {0 if value == 7 else value for value in values}
        parsed[name] = values
    return parsed


def next_run(expression: str, *, after: datetime | None = None, horizon_days: int = 366) -> datetime:
    """返回严格晚于 after 的下一次触发时间（UTC，分钟精度）。"""

    spec = parse(expression)
    base = (after or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(second=0, microsecond=0)
    cursor = base + timedelta(minutes=1)
    limit = base + timedelta(days=horizon_days)
    while cursor <= limit:
        # cron 的「日」与「周」是或关系：两者都受限时任一匹配即可
        day_ok = cursor.day in spec["day"]
        weekday_ok = (cursor.weekday() + 1) % 7 in spec["weekday"]
        dom_restricted = len(spec["day"]) < 31
        dow_restricted = len(spec["weekday"]) < 7
        if dom_restricted and dow_restricted:
            calendar_ok = day_ok or weekday_ok
        elif dom_restricted:
            calendar_ok = day_ok
        elif dow_restricted:
            calendar_ok = weekday_ok
        else:
            calendar_ok = True

        if (
            cursor.minute in spec["minute"]
            and cursor.hour in spec["hour"]
            and cursor.month in spec["month"]
            and calendar_ok
        ):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValidationError(f"在未来 {horizon_days} 天内找不到 cron 触发时间：{expression}")

