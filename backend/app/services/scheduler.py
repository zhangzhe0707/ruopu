"""定时执行的调度循环（此前缺失的一环）。

发现过程：`orchestration.due_schedules()` 写好了、`next_run_at` 也一直在算，但全仓
没有任何调用方——也就是说「定时执行」只有人点「立即运行」才会动，到点不会自动跑。
接口、页面、字段都齐，唯独驱动它的循环不存在，是最典型的「看起来实现了」。

三个约束：
1. **跨租户扫描**：到期判断必须看所有租户的 schedule，所以要 system_scope；
   而执行必须在各自租户的作用域内完成（审计、用量、RLS 都要拿到正确租户）。
2. **不重复执行**：用 `next_run_at` 做 compare-and-swap 抢占——多副本同时扫描时，
   只有一个能把这一条推进到下一次，另一个拿到 rowcount=0 直接跳过。不引入额外锁表。
3. **失败不外溢**：单条失败只记日志，不能把循环线程打死。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from sqlalchemy import select, update

from app.core import db
from app.core.config import get_settings
from app.core.tenant_context import TenantContext, bound, system_scope
from app.models.orchestration import Schedule
from app.services import audit, cron, orchestration

logger = logging.getLogger("ruopu.scheduler")

_stop = threading.Event()
_thread: threading.Thread | None = None


def _due_targets(limit: int) -> list[tuple[str, str, datetime | None]]:
    """跨租户取到期的 schedule（只取必要字段，避免会话关闭后对象失效）。"""

    with db.session_scope() as session:
        with system_scope(session, "scheduler.scan"):
            rows = orchestration.due_schedules(session)
            return [(row.id, row.tenant_id, row.next_run_at) for row in rows[:limit]]


def _claim(session, schedule_id: str, tenant_id: str, observed: datetime | None) -> bool:
    """把这一条推进到下一次执行，返回是否由本次调用抢到。

    条件里带上 `next_run_at == observed`：谁先把这一行改掉，谁负责执行，
    另一个实例拿不到行。比「加一把全局锁」便宜，也不需要额外的锁表。
    抢占成功后 `execute_schedule` 结束时还会按实际时间再推一次，两次结果一致。
    """

    row = session.scalars(
        select(Schedule).where(Schedule.id == schedule_id, Schedule.tenant_id == tenant_id)
    ).first()
    if row is None:
        return False
    try:
        next_at = cron.next_run(row.cron, after=datetime.now(timezone.utc))
    except Exception:  # noqa: BLE001
        # cron 表达式坏了：不再到期触发，避免每一轮都撞同一个错误；由界面报错纠正
        logger.warning("定时任务 cron 无效，已停止自动触发 schedule=%s cron=%r", schedule_id, row.cron)
        next_at = None
    result = session.execute(
        update(Schedule)
        .where(Schedule.id == schedule_id, Schedule.next_run_at == observed)
        .values(next_run_at=next_at)
    )
    return result.rowcount == 1


def run_due(limit: int = 5) -> dict:
    """执行一轮到期扫描。返回本轮统计，便于测试断言与运维观测。"""

    targets = _due_targets(limit)
    executed = skipped = failed = 0
    for schedule_id, tenant_id, observed in targets:
        try:
            with db.session_scope() as session:
                # 租户作用域内执行：审计、用量、RLS 都需要正确的租户上下文
                with bound(
                    session,
                    TenantContext(tenant_id=tenant_id, user_id="", role="admin", via="scheduler"),
                ):
                    if not _claim(session, schedule_id, tenant_id, observed):
                        session.rollback()
                        skipped += 1
                        continue
                    schedule = orchestration.get_schedule(session, schedule_id)
                    orchestration.execute_schedule(session, schedule)
                    audit.log(
                        session,
                        action="schedule.auto_run",
                        target=schedule_id,
                        detail={"tenant_id": tenant_id},
                    )
            executed += 1
        except Exception:  # noqa: BLE001
            failed += 1
            logger.exception("定时任务自动执行失败 schedule=%s tenant=%s", schedule_id, tenant_id)
    return {"due": len(targets), "executed": executed, "skipped": skipped, "failed": failed}


def _loop(interval: int) -> None:
    logger.info("定时执行调度已启动：每 %s 秒扫描一次", interval)
    while not _stop.is_set():
        try:
            summary = run_due()
            if summary["executed"] or summary["failed"]:
                logger.info(
                    "定时执行：到期 %s，执行 %s，跳过 %s，失败 %s",
                    summary["due"],
                    summary["executed"],
                    summary["skipped"],
                    summary["failed"],
                )
        except Exception:  # noqa: BLE001
            # 循环本身绝不允许退出：数据库瞬时不可用、被策略拒绝都要活到下一轮
            logger.exception("调度扫描异常，下一轮继续")
        _stop.wait(interval)
    logger.info("定时执行调度已停止")


def start() -> bool:
    """启动后台调度线程。已启动或配置关闭时返回 False。"""

    global _thread
    settings = get_settings()
    if not settings.scheduler_enabled:
        logger.info("定时执行调度未启用（SCHEDULER_ENABLED=0）")
        return False
    if _thread is not None and _thread.is_alive():
        return False
    _stop.clear()
    _thread = threading.Thread(
        target=_loop,
        args=(max(5, settings.scheduler_interval_seconds),),
        name="ruopu-scheduler",
        daemon=True,
    )
    _thread.start()
    return True


def stop(timeout: float = 5.0) -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=timeout)
        _thread = None
