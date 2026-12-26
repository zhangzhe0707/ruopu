"""工作台聚合接口验收：字段齐全、跨租户隔离、未鉴权拒绝。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant

OVERVIEW_KEYS = {
    "tenant",
    "usage",
    "pending_approvals",
    "documents",
    "members",
    "channel",
    "recent_sessions",
    "next_schedule_at",
    "run_band",
}

USAGE_KEYS = {"period", "tokens_used", "tokens_limit", "requests", "rpm_limit"}
CHANNEL_KEYS = {"kind", "model", "configured", "reason"}


def test_overview_returns_all_fields(client):
    owner = register_tenant(client, email="owner@overview.test", tenant_name="Overview")
    headers = auth_headers(owner)

    response = client.get("/api/workspace/overview", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    assert set(body) == OVERVIEW_KEYS
    assert set(body["usage"]) == USAGE_KEYS
    assert set(body["channel"]) == CHANNEL_KEYS

    assert body["tenant"]["id"] == owner["tenant"]["id"]
    assert body["tenant"]["role"] == "owner"
    assert body["members"] == 1
    assert body["documents"] == 0
    assert body["pending_approvals"] == 0
    assert body["recent_sessions"] == []
    assert body["next_schedule_at"] is None

    # 新增只读字段：24 小时 × 15 分钟 = 96 个桶
    assert isinstance(body["run_band"], list)
    assert len(body["run_band"]) == 96
    assert set(body["run_band"][0]) == {
        "bucket_start",
        "runs",
        "completed",
        "failed",
        "pending_approvals",
    }
    assert isinstance(body["usage"]["tokens_used"], int)
    assert body["channel"]["kind"] in {"stub", "platform", "tenant"}
    assert body["channel"]["configured"] is (body["channel"]["kind"] != "stub")


def test_overview_recent_sessions_capped_and_cross_tenant_isolated(client):
    acme = register_tenant(client, email="owner@acme-ov.test", tenant_name="Acme")
    acme_headers = auth_headers(acme)

    created: list[str] = []
    for index in range(7):
        response = client.post(
            "/api/chat/sessions",
            headers=acme_headers,
            json={"title": f"Acme 会话 {index}"},
        )
        assert response.status_code == 200, response.text
        created.append(response.json()["id"])

    client.post(
        "/api/knowledge/text",
        headers=acme_headers,
        json={"title": "Acme 制度", "content": "出差报销需在 15 个工作日内提交。"},
    )

    acme_overview = client.get("/api/workspace/overview", headers=acme_headers).json()
    assert acme_overview["documents"] == 1
    assert len(acme_overview["recent_sessions"]) == 5
    acme_titles = {item["title"] for item in acme_overview["recent_sessions"]}
    assert all(title.startswith("Acme 会话") for title in acme_titles)

    globex = register_tenant(client, email="owner@globex-ov.test", tenant_name="Globex")
    globex_overview = client.get("/api/workspace/overview", headers=auth_headers(globex)).json()

    assert globex_overview["recent_sessions"] == []
    assert globex_overview["documents"] == 0
    assert globex_overview["members"] == 1
    assert globex_overview["tenant"]["id"] != acme["tenant"]["id"]

    # 用 A 的令牌拿到的会话 id 不能在 B 的上下文里被读到
    leak = client.get(f"/api/chat/sessions/{created[0]}", headers=auth_headers(globex))
    assert leak.status_code == 404


def test_overview_requires_authentication(client):
    response = client.get("/api/workspace/overview")
    assert response.status_code == 401, response.text

    bad = client.get("/api/workspace/overview", headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401, bad.text
