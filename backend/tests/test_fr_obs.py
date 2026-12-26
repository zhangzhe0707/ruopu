"""FR-OBS-001..010 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="OBS 租户")
    return owner, auth_headers(owner)


def _chat(client, headers, text: str = "写一句话") -> dict:
    chat = client.post("/api/chat/sessions", headers=headers, json={"title": "观测"})
    chat_id = chat.json()["id"]
    response = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": text, "use_knowledge": False},
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- 001 反馈

def test_fr_obs_001_normal(client):
    _owner, headers = _tenant(client, "obs001@acme.test")
    turn = _chat(client, headers)
    message_id = turn["messages"][-1]["id"]
    response = client.post(
        f"/api/chat/messages/{message_id}/feedback",
        headers=headers,
        json={"rating": "up", "comment": "答得准"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["rating"] == "up"
    again = client.post(
        f"/api/chat/messages/{message_id}/feedback",
        headers=headers,
        json={"rating": "down"},
    )
    assert again.json()["rating"] == "down"  # 同一人重复反馈覆盖


def test_fr_obs_001_invalid(client):
    _owner, headers = _tenant(client, "obs001bad@acme.test")
    bad_rating = client.post(
        "/api/chat/messages/msg_x/feedback", headers=headers, json={"rating": "meh"}
    )
    assert bad_rating.status_code == 422
    missing = client.post(
        "/api/chat/messages/msg_missing/feedback", headers=headers, json={"rating": "up"}
    )
    assert missing.status_code == 404


# ---------------------------------------------------------------- 002 追踪

def test_fr_obs_002_normal(client):
    _owner, headers = _tenant(client, "obs002@acme.test")
    turn = _chat(client, headers)
    trace_id = turn["turn_id"]
    detail = client.get(f"/api/traces/{trace_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    names = [span["name"] for span in detail.json()["spans"]]
    assert "chat.turn" in names
    listed = client.get("/api/observability/traces", headers=headers).json()
    assert any(item["trace_id"] == trace_id for item in listed)


def test_fr_obs_002_invalid(client):
    _owner, headers = _tenant(client, "obs002bad@acme.test")
    missing = client.get("/api/traces/trace_missing", headers=headers)
    assert missing.status_code == 404


# ---------------------------------------------------------------- 003 检索

def test_fr_obs_003_normal(client):
    _owner, headers = _tenant(client, "obs003@acme.test")
    snapshot = client.get("/api/observability/retrieval", headers=headers)
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert body["searches"] >= 0 and 0 <= body["refusal_rate"] <= 1
    assert "avg_top_score" in body


def test_fr_obs_003_invalid(client):
    anonymous = client.get("/api/observability/retrieval")
    assert anonymous.status_code == 401


# ---------------------------------------------------------------- 004 复核

def test_fr_obs_004_normal(client):
    _owner, headers = _tenant(client, "obs004@acme.test")
    turn = _chat(client, headers)
    message_id = turn["messages"][-1]["id"]
    client.post(
        f"/api/chat/messages/{message_id}/feedback", headers=headers, json={"rating": "down"}
    )
    overview = client.get("/api/observability/feedback", headers=headers).json()
    assert overview["down"] == 1 and overview["unreviewed"] == 1
    reviewed = client.post(
        f"/api/observability/feedback/{message_id}/review",
        headers=headers,
        json={"verdict": "incorrect", "note": "数字不对"},
    )
    assert reviewed.status_code == 200 and reviewed.json()["verdict"] == "incorrect"
    after = client.get("/api/observability/feedback", headers=headers).json()
    assert after["unreviewed"] == 0


def test_fr_obs_004_invalid(client):
    _owner, headers = _tenant(client, "obs004bad@acme.test")
    no_feedback = client.post(
        "/api/observability/feedback/msg_missing/review", headers=headers,
        json={"verdict": "correct"},
    )
    assert no_feedback.status_code == 404
    turn = _chat(client, headers)
    message_id = turn["messages"][-1]["id"]
    client.post(
        f"/api/chat/messages/{message_id}/feedback", headers=headers, json={"rating": "up"}
    )
    bad_verdict = client.post(
        f"/api/observability/feedback/{message_id}/review", headers=headers,
        json={"verdict": "maybe"},
    )
    assert bad_verdict.status_code == 422


# ---------------------------------------------------------------- 005 用量

def test_fr_obs_005_normal(client):
    _owner, headers = _tenant(client, "obs005@acme.test")
    _chat(client, headers)
    usage = client.get("/api/observability/model-usage", headers=headers)
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["items"] and body["total_tokens"] >= 0
    assert {"day", "model", "requests", "tokens", "failures"} <= set(body["items"][0])


def test_fr_obs_005_invalid(client):
    anonymous = client.get("/api/observability/model-usage")
    assert anonymous.status_code == 401


# ---------------------------------------------------------------- 006 流程

def test_fr_obs_006_normal(client):
    _owner, headers = _tenant(client, "obs006@acme.test")
    workflow = client.post(
        "/api/workflows",
        headers=headers,
        json={"name": "观测流程", "mode": "sequential", "steps": [{"key": "a", "instruction": "写一句话"}]},
    ).json()
    client.post(f"/api/workflows/{workflow['id']}/run", headers=headers, json={"input": "x"})
    metrics = client.get("/api/observability/workflows", headers=headers)
    assert metrics.status_code == 200, metrics.text
    items = metrics.json()["items"]
    assert items and items[0]["runs"] >= 1


def test_fr_obs_006_invalid(client):
    anonymous = client.get("/api/observability/workflows")
    assert anonymous.status_code == 401


# ---------------------------------------------------------------- 007 告警

def test_fr_obs_007_normal(client):
    _owner, headers = _tenant(client, "obs007@acme.test")
    created = client.post(
        "/api/observability/alerts",
        headers=headers,
        json={"key": "refusal", "metric": "refusal_rate", "comparator": ">=", "threshold": 0},
    )
    assert created.status_code == 201, created.text
    evaluated = client.post("/api/observability/alerts/evaluate", headers=headers)
    assert evaluated.status_code == 200
    assert evaluated.json()["triggered"]
    listed = client.get("/api/observability/alerts", headers=headers).json()
    assert listed["events"] and listed["events"][0]["status"] == "open"
    acked = client.post(
        f"/api/observability/alerts/{listed['events'][0]['id']}/ack", headers=headers
    )
    assert acked.status_code == 200 and acked.json()["status"] == "acked"


def test_fr_obs_007_invalid(client):
    _owner, headers = _tenant(client, "obs007bad@acme.test")
    bad_metric = client.post(
        "/api/observability/alerts", headers=headers,
        json={"key": "x", "metric": "cpu"},
    )
    assert bad_metric.status_code == 422
    bad_window = client.post(
        "/api/observability/alerts", headers=headers,
        json={"key": "y", "metric": "refusal_rate", "window_minutes": 0},
    )
    assert bad_window.status_code == 422


# ---------------------------------------------------------------- 008 日志

def test_fr_obs_008_normal(client):
    _owner, headers = _tenant(client, "obs008@acme.test")
    created = client.post(
        "/api/observability/logs",
        headers=headers,
        json={"level": "warn", "source": "test", "message": "配额接近上限", "turn_id": "trn_1"},
    )
    assert created.status_code == 201
    rows = client.get("/api/observability/logs?keyword=配额", headers=headers).json()
    assert len(rows) == 1 and rows[0]["level"] == "warn"
    exported = client.get("/api/observability/logs/export?level=warn", headers=headers)
    assert exported.status_code == 200
    assert "text/csv" in exported.headers["content-type"]
    assert "配额接近上限" in exported.text


def test_fr_obs_008_invalid(client):
    anonymous = client.get("/api/observability/logs")
    assert anonymous.status_code == 401
    _owner, headers = _tenant(client, "obs008bad@acme.test")
    empty = client.post(
        "/api/observability/logs", headers=headers, json={"message": ""}
    )
    # 空日志允许写入但不产生有效内容，这里校验查询参数边界
    assert empty.status_code in {201}
    rows = client.get("/api/observability/logs?limit=0", headers=headers).json()
    assert isinstance(rows, list)


# ---------------------------------------------------------------- 009 订阅

def test_fr_obs_009_normal(client):
    _owner, headers = _tenant(client, "obs009@acme.test")
    created = client.post(
        "/api/observability/reports",
        headers=headers,
        json={"name": "周报", "kind": "weekly", "recipients": ["ops@acme.test"]},
    )
    assert created.status_code == 201, created.text
    listed = client.get("/api/observability/reports", headers=headers).json()
    assert listed[0]["name"] == "周报" and listed[0]["recipients"] == ["ops@acme.test"]


def test_fr_obs_009_invalid(client):
    _owner, headers = _tenant(client, "obs009bad@acme.test")
    bad_kind = client.post(
        "/api/observability/reports", headers=headers,
        json={"name": "x", "kind": "hourly"},
    )
    assert bad_kind.status_code == 422
    no_name = client.post(
        "/api/observability/reports", headers=headers, json={"name": " "}
    )
    assert no_name.status_code == 422


# ---------------------------------------------------------------- 010 保留

def test_fr_obs_010_normal(client):
    _owner, headers = _tenant(client, "obs010@acme.test")
    created = client.put(
        "/api/admin/retention",
        headers=headers,
        json={"data_type": "chat_messages", "days": 90, "action": "mask",
              "mask_fields": ["content"]},
    )
    assert created.status_code == 200, created.text
    assert created.json()["days"] == 90
    listed = client.get("/api/admin/retention", headers=headers).json()
    assert listed[0]["data_type"] == "chat_messages"
    assert listed[0]["mask_fields"] == ["content"]


def test_fr_obs_010_invalid(client):
    _owner, headers = _tenant(client, "obs010bad@acme.test")
    zero_days = client.put(
        "/api/admin/retention", headers=headers,
        json={"data_type": "logs", "days": 0},
    )
    assert zero_days.status_code == 422
    bad_action = client.put(
        "/api/admin/retention", headers=headers,
        json={"data_type": "logs", "days": 30, "action": "purge"},
    )
    assert bad_action.status_code == 422
