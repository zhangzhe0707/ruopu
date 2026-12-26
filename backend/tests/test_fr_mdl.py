"""FR-MDL-001..010 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="MDL 租户")
    return owner, auth_headers(owner)


def _model(client, headers, model_id: str = "ruopu-default", **extra) -> dict:
    response = client.put(
        "/api/admin/models",
        headers=headers,
        json={"model_id": model_id, "provider": "local", "label": model_id, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- 001 目录

def test_fr_mdl_001_normal(client):
    _owner, headers = _tenant(client, "mdl001@acme.test")
    created = _model(client, headers, "ruopu-default", context_window=32000)
    assert created["model_id"] == "ruopu-default" and created["context_window"] == 32000
    listed = client.get("/api/admin/models", headers=headers).json()
    assert [item["model_id"] for item in listed] == ["ruopu-default"]
    disabled = _model(client, headers, "ruopu-default", status="disabled")
    assert disabled["status"] == "disabled"


def test_fr_mdl_001_invalid(client):
    _owner, headers = _tenant(client, "mdl001bad@acme.test")
    bad_id = client.put(
        "/api/admin/models", headers=headers, json={"model_id": "bad model!"}
    )
    assert bad_id.status_code == 422
    bad_status = client.put(
        "/api/admin/models", headers=headers,
        json={"model_id": "ok-model", "status": "on"}
    )
    assert bad_status.status_code == 422


# ---------------------------------------------------------------- 002 凭据

def test_fr_mdl_002_normal(client):
    _owner, headers = _tenant(client, "mdl002@acme.test")
    rotated = client.post(
        "/api/admin/model-credentials",
        headers=headers,
        json={"provider": "openai", "env_var": "OPENAI_API_KEY"},
    )
    assert rotated.status_code == 201, rotated.text
    body = rotated.json()
    assert body["env_var"] == "OPENAI_API_KEY"
    assert body["present"] is False  # 环境里没有配，如实回报
    assert "secret" not in body
    listed = client.get("/api/admin/model-credentials", headers=headers).json()
    assert [item["provider"] for item in listed] == ["openai"]


def test_fr_mdl_002_invalid(client):
    _owner, headers = _tenant(client, "mdl002bad@acme.test")
    plaintext = client.post(
        "/api/admin/model-credentials",
        headers=headers,
        json={"provider": "openai", "env_var": "OPENAI_API_KEY", "api_key": "sk-xxx"},
    )
    assert plaintext.status_code == 422
    bad_env = client.post(
        "/api/admin/model-credentials",
        headers=headers,
        json={"provider": "openai", "env_var": "bad-name"},
    )
    assert bad_env.status_code == 422


# ---------------------------------------------------------------- 003 能力

def test_fr_mdl_003_normal(client):
    _owner, headers = _tenant(client, "mdl003@acme.test")
    _model(client, headers)
    updated = client.put(
        "/api/admin/models/ruopu-default/capabilities",
        headers=headers,
        json={"capability": "tools", "supported": True, "note": "支持工具调用"},
    )
    assert updated.status_code == 200, updated.text
    listed = client.get(
        "/api/admin/models/ruopu-default/capabilities", headers=headers
    ).json()
    assert listed[0]["capability"] == "tools" and listed[0]["supported"] is True


def test_fr_mdl_003_invalid(client):
    _owner, headers = _tenant(client, "mdl003bad@acme.test")
    _model(client, headers)
    unknown_cap = client.put(
        "/api/admin/models/ruopu-default/capabilities",
        headers=headers,
        json={"capability": "telepathy"},
    )
    assert unknown_cap.status_code == 422
    unknown_model = client.put(
        "/api/admin/models/ghost/capabilities",
        headers=headers,
        json={"capability": "tools"},
    )
    assert unknown_model.status_code == 404


# ---------------------------------------------------------------- 004 路由

def test_fr_mdl_004_normal(client):
    _owner, headers = _tenant(client, "mdl004@acme.test")
    _model(client, headers, "primary")
    _model(client, headers, "backup")
    route = client.put(
        "/api/admin/model-routes",
        headers=headers,
        json={"capability": "default", "chain": ["primary", "backup"]},
    )
    assert route.status_code == 200, route.text
    assert route.json()["chain"] == ["primary", "backup"]
    listed = client.get("/api/admin/model-routes", headers=headers).json()
    assert listed[0]["capability"] == "default"


def test_fr_mdl_004_invalid(client):
    _owner, headers = _tenant(client, "mdl004bad@acme.test")
    _model(client, headers, "primary")
    empty = client.put(
        "/api/admin/model-routes", headers=headers,
        json={"capability": "default", "chain": []},
    )
    assert empty.status_code == 422
    ghost = client.put(
        "/api/admin/model-routes", headers=headers,
        json={"capability": "default", "chain": ["primary", "ghost"]},
    )
    assert ghost.status_code == 404


# ---------------------------------------------------------------- 005 熔断

def test_fr_mdl_005_normal(client):
    _owner, headers = _tenant(client, "mdl005@acme.test")
    _model(client, headers, "primary")
    _model(client, headers, "backup")
    client.put(
        "/api/admin/model-routes", headers=headers,
        json={"capability": "default", "chain": ["primary", "backup"]},
    )
    for _ in range(3):
        client.post("/api/diagnostics/model/breakers/primary/fail", headers=headers, json={"error": "timeout"})
    state = client.get("/api/diagnostics/model/breakers", headers=headers)
    assert state.status_code == 200, state.text
    breakers = {item["model_id"]: item for item in state.json()["breakers"]}
    assert breakers["primary"]["state"] == "open"
    effective = {item["capability"]: item["effective_chain"] for item in state.json()["routes"]}
    assert effective["default"] == ["backup"]


def test_fr_mdl_005_invalid(client):
    _owner, headers = _tenant(client, "mdl005bad@acme.test")
    missing = client.post("/api/diagnostics/model/breakers/ghost/reset", headers=headers)
    assert missing.status_code == 404


# ---------------------------------------------------------------- 006 限流

def test_fr_mdl_006_normal(client):
    _owner, headers = _tenant(client, "mdl006@acme.test")
    created = client.put(
        "/api/admin/rate-limits",
        headers=headers,
        json={"scope": "tenant", "rpm": 30, "daily_tokens": 100000, "concurrent": 2},
    )
    assert created.status_code == 200, created.text
    assert created.json()["rpm"] == 30
    listed = client.get("/api/admin/rate-limits", headers=headers).json()
    assert listed[0]["daily_tokens"] == 100000


def test_fr_mdl_006_invalid(client):
    _owner, headers = _tenant(client, "mdl006bad@acme.test")
    zero_rpm = client.put(
        "/api/admin/rate-limits", headers=headers, json={"rpm": 0}
    )
    assert zero_rpm.status_code == 422
    bad_scope = client.put(
        "/api/admin/rate-limits", headers=headers, json={"scope": "global"}
    )
    assert bad_scope.status_code == 422


# ---------------------------------------------------------------- 007 再生成

def test_fr_mdl_007_normal(client):
    _owner, headers = _tenant(client, "mdl007@acme.test")
    chat = client.post("/api/chat/sessions", headers=headers, json={"title": "重生成测试"})
    chat_id = chat.json()["id"]
    sent = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "写一句话", "use_knowledge": False},
    )
    assert sent.status_code == 200, sent.text
    regenerated = client.post(f"/api/chat/sessions/{chat_id}/regenerate", headers=headers)
    assert regenerated.status_code == 200, regenerated.text
    assert regenerated.json()["seq"] > 0 and regenerated.json()["content"]
    events = client.get(
        f"/api/chat/sessions/{chat_id}/generation-events", headers=headers
    ).json()
    kinds = [item["kind"] for item in events]
    assert "start" in kinds and "done" in kinds


def test_fr_mdl_007_invalid(client):
    _owner, headers = _tenant(client, "mdl007bad@acme.test")
    missing = client.post("/api/chat/sessions/chs_missing/regenerate", headers=headers)
    assert missing.status_code == 404
    chat = client.post("/api/chat/sessions", headers=headers, json={"title": "空会话"})
    empty = client.post(
        f"/api/chat/sessions/{chat.json()['id']}/regenerate", headers=headers
    )
    assert empty.status_code == 409


# ---------------------------------------------------------------- 008 模板

def test_fr_mdl_008_normal(client):
    _owner, headers = _tenant(client, "mdl008@acme.test")
    first = client.put(
        "/api/admin/prompt-templates", headers=headers,
        json={"key": "summary", "content": "总结 {{input}}", "variables": ["input"]},
    )
    assert first.status_code == 200 and first.json()["version"] == 1
    second = client.put(
        "/api/admin/prompt-templates", headers=headers,
        json={"key": "summary", "content": "用三点总结 {{input}}", "variables": ["input"]},
    )
    assert second.json()["version"] == 2
    listed = client.get("/api/admin/prompt-templates?key=summary", headers=headers).json()
    assert [item["version"] for item in listed] == [2, 1]
    assert listed[1]["status"] == "archived"


def test_fr_mdl_008_invalid(client):
    _owner, headers = _tenant(client, "mdl008bad@acme.test")
    empty = client.put(
        "/api/admin/prompt-templates", headers=headers,
        json={"key": "summary", "content": "  "},
    )
    assert empty.status_code == 422
    no_key = client.put(
        "/api/admin/prompt-templates", headers=headers, json={"content": "x"}
    )
    assert no_key.status_code == 422


# ---------------------------------------------------------------- 009 安全

def test_fr_mdl_009_normal(client):
    _owner, headers = _tenant(client, "mdl009@acme.test")
    rule = client.put(
        "/api/admin/safety-rules", headers=headers,
        json={"key": "phone", "pattern": "\\d{11}", "action": "mask", "category": "pii"},
    )
    assert rule.status_code == 200, rule.text
    checked = client.post(
        "/api/admin/safety-rules/check", headers=headers,
        json={"text": "联系电话 13800138000 请勿外传"},
    )
    assert checked.status_code == 200
    assert checked.json()["blocked"] is False
    assert "13800138000" not in checked.json()["text"]
    assert checked.json()["hits"] == ["phone"]


def test_fr_mdl_009_invalid(client):
    _owner, headers = _tenant(client, "mdl009bad@acme.test")
    bad_regex = client.put(
        "/api/admin/safety-rules", headers=headers,
        json={"key": "broken", "pattern": "["},
    )
    assert bad_regex.status_code == 422
    bad_action = client.put(
        "/api/admin/safety-rules", headers=headers,
        json={"key": "x", "pattern": "a", "action": "log"},
    )
    assert bad_action.status_code == 422


# ---------------------------------------------------------------- 010 评测

def test_fr_mdl_010_normal(client):
    _owner, headers = _tenant(client, "mdl010@acme.test")
    _model(client, headers, "model-a")
    _model(client, headers, "model-b")
    evaluated = client.post(
        "/api/admin/model-evals",
        headers=headers,
        json={"prompt": "写一句合同摘要", "model_ids": ["model-a", "model-b"]},
    )
    assert evaluated.status_code == 201, evaluated.text
    body = evaluated.json()
    assert len(body["results"]) == 2
    assert set(body["scores"]) == {"model-a", "model-b"}
    assert "stub" in body["note"]
    listed = client.get("/api/admin/model-evals", headers=headers).json()
    assert len(listed) == 1


def test_fr_mdl_010_invalid(client):
    _owner, headers = _tenant(client, "mdl010bad@acme.test")
    _model(client, headers, "model-a")
    empty = client.post(
        "/api/admin/model-evals", headers=headers, json={"prompt": " ", "model_ids": ["model-a"]}
    )
    assert empty.status_code == 422
    unknown = client.post(
        "/api/admin/model-evals", headers=headers,
        json={"prompt": "x", "model_ids": ["ghost"]},
    )
    assert unknown.status_code == 404
