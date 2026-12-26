"""定时执行的调度循环。

这些用例存在的原因：调度之前**根本没有实现**——`due_schedules()` 写好了但无人调用，
`next_run_at` 一直在算却从不触发。功能看起来完整（接口、页面、字段都有），
只有真正去扫一次才会发现「到点不跑」。

执行本身（模型调用）用替身顶掉：这里验的是**调度决策**——谁到期、谁抢到、推到哪里，
而不是模型的回答质量。真执行链路由端到端脚本覆盖。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.orchestration import Schedule, ScheduleRun
from app.services import orchestration, scheduler
from tests.conftest import auth_headers, register_tenant, tenant_session


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="调度租户")
    return owner, auth_headers(owner)


def _schedule(client, headers, *, cron: str = "*/5 * * * *", name: str = "每日汇总") -> str:
    response = client.post(
        "/api/schedules",
        headers=headers,
        json={"name": name, "cron": cron, "prompt": "汇总今天的到期事项"},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _make_due(tenant_id: str, schedule_id: str, *, minutes_ago: int = 5) -> None:
    with tenant_session(tenant_id) as session:
        row = session.get(Schedule, schedule_id)
        assert row is not None
        row.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)


def _runs(tenant_id: str, schedule_id: str) -> int:
    with tenant_session(tenant_id) as session:
        return len(
            list(
                session.scalars(
                    select(ScheduleRun).where(
                        ScheduleRun.tenant_id == tenant_id, ScheduleRun.schedule_id == schedule_id
                    )
                )
            )
        )


@pytest.fixture()
def recorded(monkeypatch):
    """顶掉真实执行，只记录「谁被执行了」。"""

    calls: list[str] = []

    def fake_execute(session, schedule):
        calls.append(schedule.id)
        return {"schedule_id": schedule.id, "ok": True, "attempts": []}

    monkeypatch.setattr(orchestration, "execute_schedule", fake_execute)
    return calls


def test_due_schedule_is_executed_and_advanced(client, recorded):
    owner, headers = _tenant(client, "sched1@acme.test")
    tenant_id = owner["tenant"]["id"]
    schedule_id = _schedule(client, headers)
    _make_due(tenant_id, schedule_id)

    summary = scheduler.run_due(limit=10)

    assert recorded == [schedule_id], summary
    assert summary["executed"] == 1 and summary["failed"] == 0, summary

    # 推进到未来：否则下一轮会立刻重复触发
    with tenant_session(tenant_id) as session:
        row = session.get(Schedule, schedule_id)
        assert row is not None and row.next_run_at is not None
        next_at = row.next_run_at
        if next_at.tzinfo is None:
            next_at = next_at.replace(tzinfo=timezone.utc)
        assert next_at > datetime.now(timezone.utc) - timedelta(minutes=1)


def test_schedule_not_due_is_skipped(client, recorded):
    owner, headers = _tenant(client, "sched2@acme.test")
    schedule_id = _schedule(client, headers, cron="0 3 * * *", name="凌晨任务")

    summary = scheduler.run_due(limit=10)

    assert schedule_id not in recorded
    assert summary["executed"] == 0, summary


def test_scan_covers_all_tenants(client, recorded):
    """到期扫描必须跨租户：只扫当前请求的租户，等于别的租户的定时任务永远不跑。"""

    owner_a, headers_a = _tenant(client, "sched3a@acme.test")
    owner_b, headers_b = _tenant(client, "sched3b@acme.test")
    a = _schedule(client, headers_a, name="A 的任务")
    b = _schedule(client, headers_b, name="B 的任务")
    _make_due(owner_a["tenant"]["id"], a)
    _make_due(owner_b["tenant"]["id"], b)

    summary = scheduler.run_due(limit=20)

    assert set(recorded) == {a, b}, summary
    assert summary["executed"] == 2, summary


def test_second_scan_does_not_execute_again(client, recorded):
    owner, headers = _tenant(client, "sched4@acme.test")
    schedule_id = _schedule(client, headers)
    _make_due(owner["tenant"]["id"], schedule_id)

    scheduler.run_due(limit=10)
    summary = scheduler.run_due(limit=10)

    assert recorded == [schedule_id]
    assert summary["due"] == 0 and summary["executed"] == 0, summary


def test_claim_is_compare_and_swap(client, recorded):
    """两个实例同时看到同一条到期记录时，只有一个能抢到——否则会重复执行。"""

    owner, headers = _tenant(client, "sched5@acme.test")
    tenant_id = owner["tenant"]["id"]
    schedule_id = _schedule(client, headers)
    _make_due(tenant_id, schedule_id)

    with tenant_session(tenant_id) as session:
        row = session.get(Schedule, schedule_id)
        observed = row.next_run_at
        assert scheduler._claim(session, schedule_id, tenant_id, observed) is True
        # 第二次拿同一个 observed 值：行已被改，抢不到
        assert scheduler._claim(session, schedule_id, tenant_id, observed) is False


def test_loop_does_not_die_on_failure(client, monkeypatch):
    """单条执行失败只记失败数，不能把循环打死（否则一次数据库抖动就永久停摆）。"""

    owner, headers = _tenant(client, "sched6@acme.test")
    schedule_id = _schedule(client, headers)
    _make_due(owner["tenant"]["id"], schedule_id)

    def boom(session, schedule):
        raise RuntimeError("上游不可用")

    monkeypatch.setattr(orchestration, "execute_schedule", boom)
    summary = scheduler.run_due(limit=10)

    assert summary["failed"] == 1, summary
    assert _runs(owner["tenant"]["id"], schedule_id) == 0
