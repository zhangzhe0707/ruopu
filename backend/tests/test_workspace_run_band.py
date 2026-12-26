"""运行灯带验收：96 桶、时间递增、跨租户不可见、空租户全零。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.tenant_context import TenantContext, bound
from tests.conftest import auth_headers, register_tenant

BUCKET_KEYS = {"bucket_start", "runs", "completed", "failed", "pending_approvals"}


def _record_usage(tenant_id: str, user_id: str, *, minutes_ago: int = 1, status: str = "ok") -> None:
    """在当前租户下写一条计量流水，created_at 指到窗口内某一刻。"""

    from app.core import db
    from app.core.security import new_id
    from app.models.usage import UsageRecord

    created = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            session.add(
                UsageRecord(
                    id=new_id("use"),
                    tenant_id=tenant_id,
                    user_id=user_id,
                    agent_key="default",
                    session_id=None,
                    channel="stub",
                    provider_model="ruopu-stub",
                    prompt_tokens=6,
                    completion_tokens=4,
                    total_tokens=10,
                    latency_ms=12,
                    status=status,
                    created_at=created,
                )
            )


def _overview(client, owner) -> dict:
    response = client.get("/api/workspace/overview", headers=auth_headers(owner))
    assert response.status_code == 200, response.text
    return response.json()


def test_run_band_shape_is_96_buckets(client):
    """字段存在、共 96 项、每项四个计数与一个 ISO 时间。"""

    owner = register_tenant(client, email="band1@acme.test", tenant_name="Band1")
    band = _overview(client, owner)["run_band"]

    assert isinstance(band, list)
    assert len(band) == 96
    for item in band:
        assert set(item.keys()) == BUCKET_KEYS
        assert isinstance(item["bucket_start"], str)
        assert "T" in item["bucket_start"]
        for key in ("runs", "completed", "failed", "pending_approvals"):
            assert isinstance(item[key], int)
            assert item[key] >= 0


def test_run_band_timestamps_are_ascending_15_minute_steps(client):
    """桶时间严格递增，相邻间隔恰好 15 分钟，末桶不晚于当前时刻。"""

    owner = register_tenant(client, email="band2@acme.test", tenant_name="Band2")
    band = _overview(client, owner)["run_band"]

    stamps = [datetime.fromisoformat(item["bucket_start"]) for item in band]
    for earlier, later in zip(stamps, stamps[1:]):
        assert later - earlier == timedelta(minutes=15)
    assert stamps[-1] <= datetime.now(timezone.utc)
    assert stamps[0] == stamps[-1] - timedelta(minutes=15 * 95)


def test_run_band_is_tenant_scoped(client):
    """A 租户的运行只出现在 A 的灯带里，B 租户看到的同位置仍为零。"""

    acme = register_tenant(client, email="band-a@acme.test", tenant_name="BandA")
    globex = register_tenant(client, email="band-b@globex.test", tenant_name="BandB")

    _record_usage(acme["tenant"]["id"], acme["user"]["id"], minutes_ago=3, status="ok")
    _record_usage(acme["tenant"]["id"], acme["user"]["id"], minutes_ago=4, status="error")

    acme_band = _overview(client, acme)["run_band"]
    globex_band = _overview(client, globex)["run_band"]

    assert sum(item["runs"] for item in acme_band) == 2
    assert sum(item["completed"] for item in acme_band) == 1
    assert sum(item["failed"] for item in acme_band) == 1

    assert sum(item["runs"] for item in globex_band) == 0
    assert sum(item["completed"] for item in globex_band) == 0
    assert sum(item["failed"] for item in globex_band) == 0


def test_run_band_is_empty_for_new_tenant(client):
    """新租户没有任何运行：96 桶全零，前端据此显示全暗灯带。"""

    owner = register_tenant(client, email="band3@acme.test", tenant_name="Band3")
    band = _overview(client, owner)["run_band"]

    assert len(band) == 96
    assert all(item["runs"] == 0 for item in band)
    assert all(item["completed"] == 0 for item in band)
    assert all(item["failed"] == 0 for item in band)
    assert all(item["pending_approvals"] == 0 for item in band)
