"""FR-WF-001..012 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="WF 租户")
    return owner, auth_headers(owner)


def _workflow(client, headers, name: str = "合同核对") -> str:
    response = client.post(
        "/api/workflows",
        headers=headers,
        json={
            "name": name,
            "mode": "sequential",
            "steps": [{"key": "draft", "agent_key": "default", "instruction": "起草"}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _graph(workflow_id: str, *, human: bool = False, delay: int = 0, notify: bool = False) -> dict:
    nodes = [
        {"key": "s", "kind": "start", "label": "起点", "config": {}},
    ]
    edges = [{"from": "s", "to": "a"}]
    nodes.append({"key": "a", "kind": "agent", "label": "起草", "config": {"instruction": "写一句话"}})
    cursor = "a"
    if human:
        nodes.append(
            {
                "key": "h",
                "kind": "human",
                "label": "人工复核",
                "config": {"title": "复核", "assignees": ["me"], "mode": "any"},
            }
        )
        edges.append({"from": cursor, "to": "h"})
        cursor = "h"
    if delay:
        nodes.append({"key": "d", "kind": "delay", "label": "等待", "config": {"seconds": delay}})
        edges.append({"from": cursor, "to": "d"})
        cursor = "d"
    if notify:
        nodes.append(
            {"key": "n", "kind": "notify", "label": "通知", "config": {"message": "完成 {{input}}"}}
        )
        edges.append({"from": cursor, "to": "n"})
        cursor = "n"
    nodes.append({"key": "e", "kind": "end", "label": "终点", "config": {}})
    edges.append({"from": cursor, "to": "e"})
    return {"nodes": nodes, "edges": edges}


def _save(client, headers, workflow_id: str, graph: dict):
    return client.put(f"/api/workflows/{workflow_id}/graph", headers=headers, json=graph)


def _run(client, headers, workflow_id: str, text: str = "合同 A") -> dict:
    response = client.post(f"/api/workflows/{workflow_id}/run", headers=headers, json={"input": text})
    assert response.status_code == 200, response.text
    return response.json()


def _me(client, headers) -> str:
    return client.get("/api/auth/me", headers=headers).json()["user_id"]


# ---------------------------------------------------------------- 001 版本

def test_fr_wf_001_normal(client):
    _owner, headers = _tenant(client, "wf001@acme.test")
    workflow_id = _workflow(client, headers)
    assert _save(client, headers, workflow_id, _graph(workflow_id)).status_code == 200
    created = client.post(
        f"/api/workflows/{workflow_id}/versions", headers=headers, json={"note": "首版"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["version"] == 1 and body["status"] == "draft" and body["node_count"] >= 3
    listed = client.get(f"/api/workflows/{workflow_id}/versions", headers=headers).json()
    assert [item["version"] for item in listed] == [1]


def test_fr_wf_001_invalid(client):
    _owner, headers = _tenant(client, "wf001bad@acme.test")
    workflow_id = _workflow(client, headers)
    # 没有保存画布就建版本，应被拒绝
    response = client.post(f"/api/workflows/{workflow_id}/versions", headers=headers, json={"note": ""})
    assert response.status_code == 422
    assert "画布" in response.json()["error"]["message"]


# ---------------------------------------------------------------- 002 画布

def test_fr_wf_002_normal(client):
    _owner, headers = _tenant(client, "wf002@acme.test")
    workflow_id = _workflow(client, headers)
    first = _save(client, headers, workflow_id, _graph(workflow_id))
    assert first.status_code == 200 and first.json()["revision"] == 1
    second = _save(client, headers, workflow_id, _graph(workflow_id))
    assert second.json()["revision"] == 2
    loaded = client.get(f"/api/workflows/{workflow_id}/graph", headers=headers).json()
    assert len(loaded["nodes"]) == 3 and len(loaded["edges"]) == 2


def test_fr_wf_002_invalid(client):
    _owner, headers = _tenant(client, "wf002bad@acme.test")
    workflow_id = _workflow(client, headers)
    bad = {
        "nodes": [
            {"key": "s", "kind": "start", "config": {}},
            {"key": "e", "kind": "end", "config": {}},
        ],
        "edges": [{"from": "s", "to": "ghost"}],
    }
    response = _save(client, headers, workflow_id, bad)
    assert response.status_code == 422
    assert "不存在的节点" in response.json()["error"]["message"]


# ---------------------------------------------------------------- 003 节点类型

def test_fr_wf_003_normal(client):
    _owner, headers = _tenant(client, "wf003@acme.test")
    listed = client.get("/api/workflows/node-types", headers=headers)
    assert listed.status_code == 200
    kinds = {item["kind"] for item in listed.json()}
    assert {"start", "end", "agent", "condition", "human", "delay", "notify", "subflow"} <= kinds
    created = client.post(
        "/api/workflows/node-types",
        headers=headers,
        json={"kind": "contract_check", "label": "合同校验", "category": "action",
              "config_schema": {"level": "校验级别"}},
    )
    assert created.status_code == 201, created.text
    assert created.json()["builtin"] is False


def test_fr_wf_003_invalid(client):
    _owner, headers = _tenant(client, "wf003bad@acme.test")
    bad_name = client.post(
        "/api/workflows/node-types", headers=headers, json={"kind": "1bad", "label": "x"}
    )
    assert bad_name.status_code == 422
    override = client.post(
        "/api/workflows/node-types", headers=headers, json={"kind": "agent", "label": "覆盖"}
    )
    assert override.status_code == 409


# ---------------------------------------------------------------- 004 变量

def test_fr_wf_004_normal(client):
    _owner, headers = _tenant(client, "wf004@acme.test")
    workflow_id = _workflow(client, headers)
    response = client.put(
        f"/api/workflows/{workflow_id}/variables",
        headers=headers,
        json={"name": "threshold", "type": "number", "default_value": "10000"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["type"] == "number"
    listed = client.get(f"/api/workflows/{workflow_id}/variables", headers=headers).json()
    assert [item["name"] for item in listed] == ["threshold"]
    secret = client.put(
        f"/api/workflows/{workflow_id}/variables",
        headers=headers,
        json={"name": "api_token", "type": "string", "default_value": "s3cret", "sensitive": True},
    )
    assert secret.json()["default_value"] == "******"


def test_fr_wf_004_invalid(client):
    _owner, headers = _tenant(client, "wf004bad@acme.test")
    workflow_id = _workflow(client, headers)
    bad_name = client.put(
        f"/api/workflows/{workflow_id}/variables", headers=headers, json={"name": "1x"}
    )
    assert bad_name.status_code == 422
    bad_type = client.put(
        f"/api/workflows/{workflow_id}/variables", headers=headers, json={"name": "x", "type": "date"}
    )
    assert bad_type.status_code == 422


# ---------------------------------------------------------------- 005 人工任务

def test_fr_wf_005_normal(client):
    _owner, headers = _tenant(client, "wf005@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    graph = _graph(workflow_id, human=True)
    graph["nodes"][2]["config"]["assignees"] = [me]
    assert _save(client, headers, workflow_id, graph).status_code == 200
    run = _run(client, headers, workflow_id)
    assert run["state"]["status"] == "waiting_human"
    tasks = client.get("/api/workflows/tasks", headers=headers).json()
    assert len(tasks) == 1 and tasks[0]["status"] == "pending"
    decided = client.post(
        f"/api/workflows/tasks/{tasks[0]['id']}/decide",
        headers=headers,
        json={"decision": "approved", "reason": "没问题"},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    finished = client.get(f"/api/workflows/{workflow_id}/run-states", headers=headers).json()
    assert finished[0]["status"] == "completed"


def test_fr_wf_005_invalid(client):
    _owner, headers = _tenant(client, "wf005bad@acme.test")
    missing = client.post(
        "/api/workflows/tasks/htask_missing/decide", headers=headers,
        json={"decision": "approved"},
    )
    assert missing.status_code == 404
    # 非处理人不能决定
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    graph = _graph(workflow_id, human=True)
    graph["nodes"][2]["config"]["assignees"] = ["someone_else"]
    _save(client, headers, workflow_id, graph)
    _run(client, headers, workflow_id)
    task_id = client.get("/api/workflows/tasks", headers=headers).json()[0]["id"]
    denied = client.post(
        f"/api/workflows/tasks/{task_id}/decide", headers=headers,
        json={"decision": "approved", "signer": me},
    )
    assert denied.status_code == 422


# ---------------------------------------------------------------- 006 会签

def test_fr_wf_006_normal(client):
    _owner, headers = _tenant(client, "wf006@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    graph = _graph(workflow_id, human=True)
    graph["nodes"][2]["config"].update({"assignees": [me, "usr_peer"], "mode": "all"})
    _save(client, headers, workflow_id, graph)
    _run(client, headers, workflow_id)
    task_id = client.get("/api/workflows/tasks", headers=headers).json()[0]["id"]
    first = client.post(
        f"/api/workflows/tasks/{task_id}/decide", headers=headers, json={"decision": "approved"}
    )
    assert first.json()["status"] == "pending"
    second = client.post(
        f"/api/workflows/tasks/{task_id}/decide", headers=headers,
        json={"decision": "approved", "signer": "usr_peer"},
    )
    assert second.json()["status"] == "approved"
    assert len(second.json()["signoffs"]) == 2


def test_fr_wf_006_invalid(client):
    _owner, headers = _tenant(client, "wf006bad@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    graph = _graph(workflow_id, human=True)
    graph["nodes"][2]["config"].update({"assignees": [me, "usr_peer"], "mode": "sequential"})
    _save(client, headers, workflow_id, graph)
    _run(client, headers, workflow_id)
    task_id = client.get("/api/workflows/tasks", headers=headers).json()[0]["id"]
    # 顺序会签必须等第一个人，跳过直接签应被拒绝
    jumped = client.post(
        f"/api/workflows/tasks/{task_id}/decide", headers=headers,
        json={"decision": "approved", "signer": "usr_peer"},
    )
    assert jumped.status_code == 422
    assert "等待" in jumped.json()["error"]["message"]


# ---------------------------------------------------------------- 007 升级

def test_fr_wf_007_normal(client):
    _owner, headers = _tenant(client, "wf007@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    graph = _graph(workflow_id, human=True)
    graph["nodes"][2]["config"]["assignees"] = [me]
    _save(client, headers, workflow_id, graph)
    _run(client, headers, workflow_id)
    task_id = client.get("/api/workflows/tasks", headers=headers).json()[0]["id"]
    reminded = client.post(
        f"/api/workflows/tasks/{task_id}/remind", headers=headers, json={"detail": "快到期"}
    )
    assert reminded.status_code == 200 and reminded.json()["kind"] == "reminder"
    escalated = client.post(
        f"/api/workflows/tasks/{task_id}/escalate", headers=headers,
        json={"to_user": "usr_boss", "reason": "超时"},
    )
    assert escalated.status_code == 200
    assert escalated.json()["status"] == "escalated"
    assert "usr_boss" in escalated.json()["assignees"]


def test_fr_wf_007_invalid(client):
    _owner, headers = _tenant(client, "wf007bad@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    graph = _graph(workflow_id, human=True)
    graph["nodes"][2]["config"]["assignees"] = [me]
    _save(client, headers, workflow_id, graph)
    _run(client, headers, workflow_id)
    task_id = client.get("/api/workflows/tasks", headers=headers).json()[0]["id"]
    empty = client.post(
        f"/api/workflows/tasks/{task_id}/escalate", headers=headers, json={"to_user": ""}
    )
    assert empty.status_code == 422
    client.post(
        f"/api/workflows/tasks/{task_id}/decide", headers=headers, json={"decision": "approved"}
    )
    again = client.post(
        f"/api/workflows/tasks/{task_id}/escalate", headers=headers, json={"to_user": "usr_boss"}
    )
    assert again.status_code == 409


# ---------------------------------------------------------------- 008 补偿

def test_fr_wf_008_normal(client):
    _owner, headers = _tenant(client, "wf008@acme.test")
    workflow_id = _workflow(client, headers)
    _save(client, headers, workflow_id, _graph(workflow_id))
    run = _run(client, headers, workflow_id)
    assert run["status"] == "succeeded"
    compensated = client.post(
        f"/api/workflows/runs/{run['id']}/compensate", headers=headers, json={"reason": "撤销"}
    )
    assert compensated.status_code == 200, compensated.text
    assert compensated.json()["count"] >= 1
    assert "a" in compensated.json()["compensated"]


def test_fr_wf_008_invalid(client):
    _owner, headers = _tenant(client, "wf008bad@acme.test")
    workflow_id = _workflow(client, headers)
    me = _me(client, headers)
    # 只有起点 → 人工任务 → 终点：人工任务未决定前没有任何已成功的可补偿节点
    graph = {
        "nodes": [
            {"key": "s", "kind": "start", "config": {}},
            {"key": "h", "kind": "human", "config": {"title": "复核", "assignees": [me]}},
            {"key": "e", "kind": "end", "config": {}},
        ],
        "edges": [{"from": "s", "to": "h"}, {"from": "h", "to": "e"}],
    }
    _save(client, headers, workflow_id, graph)
    run = _run(client, headers, workflow_id)
    # 人工任务尚未决定，没有可补偿的已成功节点
    nothing = client.post(
        f"/api/workflows/runs/{run['id']}/compensate", headers=headers, json={}
    )
    assert nothing.status_code == 409
    missing = client.post(
        "/api/workflows/runs/wrun_missing/compensate", headers=headers, json={}
    )
    assert missing.status_code == 404


# ---------------------------------------------------------------- 009 运行状态

def test_fr_wf_009_normal(client):
    _owner, headers = _tenant(client, "wf009@acme.test")
    workflow_id = _workflow(client, headers)
    _save(client, headers, workflow_id, _graph(workflow_id, delay=60))
    run = _run(client, headers, workflow_id)
    assert run["state"]["status"] == "waiting_delay"
    suspended = client.post(
        f"/api/workflows/runs/{run['id']}/suspend", headers=headers, json={"reason": "暂停"}
    )
    assert suspended.status_code == 200
    assert suspended.json()["state"]["status"] == "suspended"
    terminated = client.post(
        f"/api/workflows/runs/{run['id']}/terminate", headers=headers, json={"reason": "取消"}
    )
    assert terminated.status_code == 200
    assert terminated.json()["state"]["status"] == "terminated"


def test_fr_wf_009_invalid(client):
    _owner, headers = _tenant(client, "wf009bad@acme.test")
    workflow_id = _workflow(client, headers)
    _save(client, headers, workflow_id, _graph(workflow_id))
    run = _run(client, headers, workflow_id)
    # 已完成的运行不能再挂起
    again = client.post(
        f"/api/workflows/runs/{run['id']}/suspend", headers=headers, json={}
    )
    assert again.status_code == 409
    early = client.post(
        "/api/workflows/runs/wrun_missing/resume", headers=headers, json={}
    )
    assert early.status_code == 404


# ---------------------------------------------------------------- 010 追踪回放

def test_fr_wf_010_normal(client):
    _owner, headers = _tenant(client, "wf010@acme.test")
    workflow_id = _workflow(client, headers)
    _save(client, headers, workflow_id, _graph(workflow_id, notify=True))
    run = _run(client, headers, workflow_id)
    trace = client.get(f"/api/workflows/runs/{run['id']}/trace", headers=headers)
    assert trace.status_code == 200
    body = trace.json()
    assert body["count"] >= 4
    events = [item["event"] for item in body["traces"]]
    assert "enter" in events and "exit" in events and "notify" in events
    assert all("duration_ms" in item for item in body["traces"])
    replay = client.post(f"/api/workflows/runs/{run['id']}/replay", headers=headers)
    assert replay.status_code == 200
    frames = replay.json()["frames"]
    assert len(frames) == body["count"]
    assert frames[0]["offset_ms"] <= frames[-1]["offset_ms"]


def test_fr_wf_010_invalid(client):
    _owner, headers = _tenant(client, "wf010bad@acme.test")
    missing = client.get("/api/workflows/runs/wrun_missing/trace", headers=headers)
    assert missing.status_code == 404


# ---------------------------------------------------------------- 011 职责分离

def test_fr_wf_011_normal(client):
    _owner, headers = _tenant(client, "wf011@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    assigned = client.post(
        f"/api/workflows/{workflow_id}/roles", headers=headers,
        json={"role": "designer", "user_id": me},
    )
    assert assigned.status_code == 201, assigned.text
    roles = client.get(f"/api/workflows/{workflow_id}/roles", headers=headers).json()
    assert any(item["role"] == "designer" and item["user_id"] == me for item in roles)


def test_fr_wf_011_invalid(client):
    _owner, headers = _tenant(client, "wf011bad@acme.test")
    me = _me(client, headers)
    workflow_id = _workflow(client, headers)
    client.post(
        f"/api/workflows/{workflow_id}/roles", headers=headers,
        json={"role": "designer", "user_id": me},
    )
    conflict = client.post(
        f"/api/workflows/{workflow_id}/roles", headers=headers,
        json={"role": "approver", "user_id": me},
    )
    assert conflict.status_code == 422
    assert "职责分离" in conflict.json()["error"]["message"]


# ---------------------------------------------------------------- 012 发布回滚

def test_fr_wf_012_normal(client):
    _owner, headers = _tenant(client, "wf012@acme.test")
    workflow_id = _workflow(client, headers)
    _save(client, headers, workflow_id, _graph(workflow_id))
    first = client.post(f"/api/workflows/{workflow_id}/versions", headers=headers, json={"note": "v1"})
    released = client.post(
        f"/api/workflows/{workflow_id}/release", headers=headers,
        json={"version_id": first.json()["id"], "strategy": "percentage", "percent": 20},
    )
    assert released.status_code == 201, released.text
    assert released.json()["status"] == "active" and released.json()["percent"] == 20
    rolled = client.post(f"/api/workflows/{workflow_id}/rollback", headers=headers)
    assert rolled.status_code == 200
    assert rolled.json()["rolled_back"]["status"] == "rolled_back"


def test_fr_wf_012_invalid(client):
    _owner, headers = _tenant(client, "wf012bad@acme.test")
    workflow_id = _workflow(client, headers)
    _save(client, headers, workflow_id, _graph(workflow_id))
    version = client.post(f"/api/workflows/{workflow_id}/versions", headers=headers, json={})
    bad_percent = client.post(
        f"/api/workflows/{workflow_id}/release", headers=headers,
        json={"version_id": version.json()["id"], "strategy": "percentage", "percent": 0},
    )
    assert bad_percent.status_code == 422
    missing_version = client.post(
        f"/api/workflows/{workflow_id}/release", headers=headers,
        json={"version_id": "wver_missing"},
    )
    assert missing_version.status_code == 404
