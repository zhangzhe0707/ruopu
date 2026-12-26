"""编排与定时任务验收：三种拓扑、失败中断、cron 计算、重试历史。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.errors import ValidationError
from app.services import cron
from tests.conftest import auth_headers, register_tenant


def _workflow(client, headers, *, name: str, mode: str, steps: list[dict]) -> dict:
    response = client.post("/api/workflows", headers=headers, json={"name": name, "mode": mode, "steps": steps})
    assert response.status_code == 200, response.text
    return response.json()


def test_sequential_workflow_runs_and_records_artifacts(client):
    owner = register_tenant(client, email="or1@acme.test", tenant_name="OR1")
    headers = auth_headers(owner)
    steps = [
        {"key": "collect", "instruction": "收集本周进展"},
        {"key": "summarize", "instruction": "汇总成周报"},
    ]
    workflow = _workflow(client, headers, name="周报生成", mode="sequential", steps=steps)

    run = client.post(f"/api/workflows/{workflow['id']}/run", headers=headers, json={"input": "本周做了三件事"})
    assert run.status_code == 200, run.text
    payload = run.json()
    assert payload["status"] == "succeeded"
    assert [item["node_key"] for item in payload["artifacts"]] == ["collect", "summarize"]
    assert all(item["output"] for item in payload["artifacts"])

    runs = client.get(f"/api/workflows/{workflow['id']}/runs", headers=headers).json()
    assert runs and runs[0]["status"] == "succeeded"


def test_parallel_workflow_runs_all_nodes(client):
    owner = register_tenant(client, email="or2@acme.test", tenant_name="OR2")
    headers = auth_headers(owner)
    steps = [
        {"key": "market", "instruction": "调研市场"},
        {"key": "tech", "instruction": "调研技术"},
    ]
    workflow = _workflow(client, headers, name="并行调研", mode="parallel", steps=steps)
    payload = client.post(f"/api/workflows/{workflow['id']}/run", headers=headers, json={"input": "做一个方案"}).json()
    assert payload["status"] == "succeeded", payload
    assert len(payload["artifacts"]) == 2


def test_supervisor_workflow_passes_context(client):
    owner = register_tenant(client, email="or3@acme.test", tenant_name="OR3")
    headers = auth_headers(owner)
    steps = [
        {"key": "plan", "instruction": "拆解任务并给出计划"},
        {"key": "execute", "instruction": "按计划执行"},
        {"key": "review", "instruction": "复核结果"},
    ]
    workflow = _workflow(client, headers, name="主管编排", mode="supervisor", steps=steps)
    payload = client.post(f"/api/workflows/{workflow['id']}/run", headers=headers, json={"input": "发布新功能"}).json()
    assert payload["status"] == "succeeded", payload
    assert [item["node_key"] for item in payload["artifacts"]] == ["plan", "execute", "review"]


def test_failure_stops_remaining_nodes(client, monkeypatch):
    owner = register_tenant(client, email="or4@acme.test", tenant_name="OR4")
    headers = auth_headers(owner)
    steps = [
        {"key": "ok1", "instruction": "第一步"},
        {"key": "boom", "instruction": "FAIL 这一步会失败"},
        {"key": "ok2", "instruction": "第三步不应执行"},
    ]
    workflow = _workflow(client, headers, name="失败中断", mode="sequential", steps=steps)

    from app.services import agent_client

    original = agent_client.run_turn

    def fake_run_turn(session, prompt, *, agent_key="default", title="任务执行"):
        if "FAIL" in prompt:
            raise RuntimeError("模拟节点失败")
        return original(session, prompt, agent_key=agent_key, title=title)

    monkeypatch.setattr(agent_client, "run_turn", fake_run_turn)

    payload = client.post(f"/api/workflows/{workflow['id']}/run", headers=headers, json={"input": ""}).json()
    assert payload["status"] == "failed"
    assert [item["node_key"] for item in payload["artifacts"]] == ["ok1", "boom"]
    assert "模拟节点失败" in payload["error"]


def test_cron_next_run_and_validation():
    now = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)
    assert cron.next_run("*/15 * * * *", after=now) == now + timedelta(minutes=15)
    assert cron.next_run("0 9 * * *", after=now) == now + timedelta(days=1)
    with pytest.raises(ValidationError):
        cron.next_run("not a cron")

    assert cron.parse("0 9 * * 1-5")["weekday"] == {1, 2, 3, 4, 5}


def test_schedule_runs_and_records_history(client):
    owner = register_tenant(client, email="sch1@acme.test", tenant_name="SCH1")
    headers = auth_headers(owner)
    created = client.post(
        "/api/schedules",
        headers=headers,
        json={"name": "每日晨报", "cron": "0 9 * * *", "prompt": "生成今天的晨报摘要", "retries": 1},
    )
    assert created.status_code == 200, created.text
    schedule = created.json()
    assert schedule["next_run_at"]

    payload = client.post(f"/api/schedules/{schedule['id']}/run", headers=headers).json()
    assert payload["ok"] is True
    assert len(payload["attempts"]) == 1
    assert payload["attempts"][0]["status"] == "succeeded"

    history = client.get(f"/api/schedules/{schedule['id']}/runs", headers=headers).json()
    assert history and history[0]["status"] == "succeeded"


def test_schedule_retries_on_failure(client, monkeypatch):
    owner = register_tenant(client, email="sch2@acme.test", tenant_name="SCH2")
    headers = auth_headers(owner)
    schedule = client.post(
        "/api/schedules",
        headers=headers,
        json={"name": "会失败的任务", "cron": "*/5 * * * *", "prompt": "必然失败", "retries": 2},
    ).json()

    from app.services import agent_client

    def always_fail(session, prompt, *, agent_key="default", title="任务执行"):
        raise RuntimeError("上游不可用")

    monkeypatch.setattr(agent_client, "run_turn", always_fail)

    payload = client.post(f"/api/schedules/{schedule['id']}/run", headers=headers).json()
    assert payload["ok"] is False
    assert len(payload["attempts"]) == 3, payload["attempts"]

    history = client.get(f"/api/schedules/{schedule['id']}/runs", headers=headers).json()
    assert {row["attempt"] for row in history} == {1, 2, 3}

