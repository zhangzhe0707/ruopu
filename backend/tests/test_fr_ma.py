"""FR-MA-001..008 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="MA 租户")
    return owner, auth_headers(owner)


def _agent(client, headers, key: str = "writer", **extra) -> dict:
    payload = {"key": key, "name": "写作", "role": "起草", "system_prompt": "你是写作助手", **extra}
    response = client.post("/api/agents", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _plan(client, headers, *, steps=None) -> dict:
    payload = {
        "goal": "写一份合同摘要",
        "steps": steps
        or [
            {"key": "draft", "agent_key": "writer", "instruction": "写一句摘要", "title": "起草"},
        ],
    }
    response = client.post("/api/agents/plans", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------- 001 智能体

def test_fr_ma_001_normal(client):
    _owner, headers = _tenant(client, "ma001@acme.test")
    created = _agent(client, headers, "reviewer", name="审阅", role="复核")
    assert created["key"] == "reviewer" and created["status"] == "active"
    listed = client.get("/api/agents", headers=headers).json()
    assert [item["key"] for item in listed] == ["reviewer"]
    detail = client.get("/api/agents/reviewer", headers=headers)
    assert detail.status_code == 200 and detail.json()["role"] == "复核"


def test_fr_ma_001_invalid(client):
    _owner, headers = _tenant(client, "ma001bad@acme.test")
    _agent(client, headers, "writer")
    duplicated = client.post("/api/agents", headers=headers, json={"key": "writer", "name": "重复"})
    assert duplicated.status_code == 409
    bad_key = client.post("/api/agents", headers=headers, json={"key": "Bad Key", "name": "x"})
    assert bad_key.status_code == 422


# ---------------------------------------------------------------- 002 计划

def test_fr_ma_002_normal(client):
    _owner, headers = _tenant(client, "ma002@acme.test")
    _agent(client, headers, "writer")
    _agent(client, headers, "reviewer")
    plan = _plan(
        client,
        headers,
        steps=[
            {"key": "draft", "agent_key": "writer", "instruction": "写摘要", "title": "起草"},
            {
                "key": "review",
                "agent_key": "reviewer",
                "instruction": "复核摘要",
                "title": "复核",
                "depends_on": ["draft"],
            },
        ],
    )
    assert [step["key"] for step in plan["steps"]] == ["draft", "review"]
    assert plan["steps"][1]["depends_on"] == ["draft"]


def test_fr_ma_002_invalid(client):
    _owner, headers = _tenant(client, "ma002bad@acme.test")
    _agent(client, headers, "writer")
    missing_dep = client.post(
        "/api/agents/plans",
        headers=headers,
        json={"goal": "g", "steps": [
            {"key": "a", "agent_key": "writer", "instruction": "x", "depends_on": ["ghost"]}
        ]},
    )
    assert missing_dep.status_code == 422
    empty_goal = client.post(
        "/api/agents/plans",
        headers=headers,
        json={"goal": " ", "steps": [{"key": "a", "agent_key": "writer", "instruction": "x"}]},
    )
    assert empty_goal.status_code == 422
    unknown_agent = client.post(
        "/api/agents/plans",
        headers=headers,
        json={"goal": "g", "steps": [{"key": "a", "agent_key": "nobody", "instruction": "x"}]},
    )
    assert unknown_agent.status_code == 404


# ---------------------------------------------------------------- 003 分派并行

def test_fr_ma_003_normal(client):
    _owner, headers = _tenant(client, "ma003@acme.test")
    _agent(client, headers, "writer")
    _agent(client, headers, "analyst", role="分析")
    plan = _plan(
        client,
        headers,
        steps=[
            {"key": "left", "agent_key": "writer", "instruction": "写左半", "title": "左"},
            {"key": "right", "agent_key": "analyst", "instruction": "写右半", "title": "右"},
        ],
    )
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={"input": "合同"})
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "completed"
    assert set(body["outputs"]) == {"left", "right"}
    groups = {item["step_key"]: item["parallel_group"] for item in body["assignments"]}
    assert groups["left"] == groups["right"] == 0


def test_fr_ma_003_invalid(client):
    _owner, headers = _tenant(client, "ma003bad@acme.test")
    missing = client.post("/api/agents/plans/apl_missing/run", headers=headers, json={})
    assert missing.status_code == 404
    _agent(client, headers, "writer", status="disabled")
    disabled = client.post(
        "/api/agents/plans",
        headers=headers,
        json={"goal": "g", "steps": [{"key": "a", "agent_key": "writer", "instruction": "x"}]},
    )
    assert disabled.status_code == 422
    assert "停用" in disabled.json()["error"]["message"]


# ---------------------------------------------------------------- 004 共享消息

def test_fr_ma_004_normal(client):
    _owner, headers = _tenant(client, "ma004@acme.test")
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    posted = client.post(
        f"/api/agents/runs/{run['run_id']}/messages",
        headers=headers,
        json={"sender": "writer", "recipient": "all", "kind": "note", "content": "请复核"},
    )
    assert posted.status_code == 201, posted.text
    messages = client.get(f"/api/agents/runs/{run['run_id']}/messages", headers=headers).json()
    kinds = [item["kind"] for item in messages]
    assert "handoff" in kinds and "note" in kinds
    seqs = [item["seq"] for item in messages]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)


def test_fr_ma_004_invalid(client):
    _owner, headers = _tenant(client, "ma004bad@acme.test")
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    empty = client.post(
        f"/api/agents/runs/{run['run_id']}/messages",
        headers=headers,
        json={"sender": "writer", "content": "  "},
    )
    assert empty.status_code == 422
    ghost = client.post(
        f"/api/agents/runs/{run['run_id']}/messages",
        headers=headers,
        json={"sender": "ghost", "content": "x"},
    )
    assert ghost.status_code == 404


# ---------------------------------------------------------------- 005 工具校验

def test_fr_ma_005_normal(client):
    _owner, headers = _tenant(client, "ma005@acme.test")
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}, "score": {"type": "number"}},
    }
    created = client.post(
        "/api/skills",
        headers=headers,
        json={"key": "summarize", "name": "摘要", "input_schema": schema},
    )
    assert created.status_code == 200, created.text
    ok = client.post(
        "/api/skills/summarize/validate",
        headers=headers,
        json={"output": {"answer": "完成", "score": 0.9}},
    )
    assert ok.status_code == 200 and ok.json()["valid"] is True
    bad = client.post(
        "/api/skills/summarize/validate",
        headers=headers,
        json={"output": {"score": "高"}},
    )
    assert bad.status_code == 200
    assert bad.json()["valid"] is False
    assert any("answer" in item for item in bad.json()["issues"])


def test_fr_ma_005_invalid(client):
    _owner, headers = _tenant(client, "ma005bad@acme.test")
    missing = client.post(
        "/api/skills/nope/validate", headers=headers, json={"output": {}}
    )
    assert missing.status_code == 404


# ---------------------------------------------------------------- 006 冲突

def test_fr_ma_006_normal(client):
    _owner, headers = _tenant(client, "ma006@acme.test")
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    created = client.post(
        "/api/agents/conflicts",
        headers=headers,
        json={
            "run_id": run["run_id"],
            "topic": "合同金额",
            "positions": [
                {"agent": "writer", "claim": "120000"},
                {"agent": "analyst", "claim": "150000"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    resolved = client.post(
        f"/api/agents/conflicts/{created.json()['id']}/resolve",
        headers=headers,
        json={"resolution": "以合同原件为准：120000"},
    )
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    listed = client.get("/api/agents/conflicts?status=resolved", headers=headers).json()
    assert len(listed) == 1


def test_fr_ma_006_invalid(client):
    _owner, headers = _tenant(client, "ma006bad@acme.test")
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    one_sided = client.post(
        "/api/agents/conflicts",
        headers=headers,
        json={"run_id": run["run_id"], "topic": "x", "positions": [{"agent": "writer"}]},
    )
    assert one_sided.status_code == 422
    conflict = client.post(
        "/api/agents/conflicts",
        headers=headers,
        json={"run_id": run["run_id"], "topic": "y",
              "positions": [{"agent": "a"}, {"agent": "b"}]},
    ).json()
    empty = client.post(
        f"/api/agents/conflicts/{conflict['id']}/resolve", headers=headers,
        json={"resolution": " "},
    )
    assert empty.status_code == 422
    client.post(
        f"/api/agents/conflicts/{conflict['id']}/resolve", headers=headers,
        json={"resolution": "按 A"},
    )
    again = client.post(
        f"/api/agents/conflicts/{conflict['id']}/resolve", headers=headers,
        json={"resolution": "按 B"},
    )
    assert again.status_code == 409


# ---------------------------------------------------------------- 007 人工接管

def test_fr_ma_007_normal(client):
    _owner, headers = _tenant(client, "ma007@acme.test")
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    taken = client.post(
        f"/api/agents/runs/{run['run_id']}/takeover",
        headers=headers,
        json={"action": "take", "agent_key": "writer", "reason": "结果不稳"},
    )
    assert taken.status_code == 200, taken.text
    assert taken.json()["status"] == "active" and taken.json()["operator"]
    released = client.post(
        f"/api/agents/runs/{run['run_id']}/takeover",
        headers=headers,
        json={"action": "release"},
    )
    assert released.status_code == 200 and released.json()["status"] == "released"


def test_fr_ma_007_invalid(client):
    _owner, headers = _tenant(client, "ma007bad@acme.test")
    missing = client.post(
        "/api/agents/runs/arun_missing/takeover", headers=headers, json={"action": "take"}
    )
    assert missing.status_code == 404
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    release_without_take = client.post(
        f"/api/agents/runs/{run['run_id']}/takeover",
        headers=headers,
        json={"action": "release"},
    )
    assert release_without_take.status_code == 409


# ---------------------------------------------------------------- 008 指标

def test_fr_ma_008_normal(client):
    _owner, headers = _tenant(client, "ma008@acme.test")
    _agent(client, headers, "writer")
    plan = _plan(client, headers)
    run = client.post(f"/api/agents/plans/{plan['id']}/run", headers=headers, json={}).json()
    metrics = client.get(f"/api/agents/runs/{run['run_id']}/metrics", headers=headers)
    assert metrics.status_code == 200, metrics.text
    agents = metrics.json()["agents"]
    assert len(agents) == 1
    entry = agents[0]
    assert entry["agent_key"] == "writer"
    assert entry["tasks"] == 1 and entry["succeeded"] == 1
    assert 0 <= entry["success_rate"] <= 1
    assert entry["handoffs"] >= 1


def test_fr_ma_008_invalid(client):
    _owner, headers = _tenant(client, "ma008bad@acme.test")
    missing = client.get("/api/agents/runs/arun_missing/metrics", headers=headers)
    assert missing.status_code == 404
