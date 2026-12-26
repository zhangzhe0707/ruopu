"""鉴权与诊断通道：API Key 鉴权、直连通道（非 Agent 内核路径）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RUOPU_ROOT = Path(__file__).resolve().parents[2]
if str(RUOPU_ROOT) not in sys.path:
    sys.path.insert(0, str(RUOPU_ROOT))

from tools.mock_llm.server import start_server  # noqa: E402

from tests.conftest import auth_headers, register_tenant  # noqa: E402


@pytest.fixture()
def mock_upstream():
    server, _thread, base_url = start_server(0)
    try:
        yield base_url
    finally:
        server.shutdown()


def test_api_key_can_authenticate_and_is_scoped_to_owner(client):
    owner = register_tenant(client, email="owner@apikey.test", tenant_name="ApiKey")
    created = client.post("/api/auth/api-keys", headers=auth_headers(owner), json={"name": "自测密钥"})
    assert created.status_code == 200, created.text
    secret = created.json()["secret"]
    assert secret.startswith("lk_")

    # 用 API Key 走鉴权，拿到与令牌一致的当前用户
    me = client.get("/api/auth/me", headers={"X-API-Key": secret})
    assert me.status_code == 200, me.text
    assert me.json()["user_id"] == owner["user"]["id"]
    assert me.json()["tenant_id"] == owner["tenant"]["id"]
    assert me.json()["via"] == "api_key"

    # 用 API Key 也能读工作台聚合，且只看到自己租户
    overview = client.get("/api/workspace/overview", headers={"X-API-Key": secret})
    assert overview.status_code == 200, overview.text
    assert overview.json()["tenant"]["id"] == owner["tenant"]["id"]

    listed = client.get("/api/auth/api-keys", headers=auth_headers(owner)).json()
    assert [row["prefix"] for row in listed] == [created.json()["prefix"]]

    # 伪造密钥必须被拒
    forged = client.get("/api/auth/me", headers={"X-API-Key": "lk_deadbeef_not-a-real-key"})
    assert forged.status_code == 401


def test_api_key_of_one_tenant_cannot_read_another(client):
    first = register_tenant(client, email="owner@key-a.test", tenant_name="KeyA")
    second = register_tenant(client, email="owner@key-b.test", tenant_name="KeyB")
    secret = client.post(
        "/api/auth/api-keys", headers=auth_headers(first), json={"name": "A 的密钥"}
    ).json()["secret"]

    me = client.get("/api/auth/me", headers={"X-API-Key": secret}).json()
    assert me["tenant_id"] == first["tenant"]["id"]
    assert me["tenant_id"] != second["tenant"]["id"]

    # A 的密钥读不到 B 的成员列表内容（各自只返回自己租户）
    members = client.get("/api/admin/members", headers={"X-API-Key": secret}).json()
    assert [row["email"] for row in members] == [first["email"]]


def test_direct_channel_reports_non_kernel_path(client, mock_upstream, monkeypatch):
    from app.core import db
    from app.core.config import reload_settings

    monkeypatch.setenv("LLM_BASE_URL", f"{mock_upstream}/v1")
    monkeypatch.setenv("LLM_API_KEY", "mock-key")
    monkeypatch.setenv("LLM_MODEL", "mock-model")
    reload_settings()
    db.reset_engine()

    owner = register_tenant(client, email="owner@direct.test", tenant_name="Direct")
    response = client.post(
        "/api/diagnostics/model/direct",
        headers=auth_headers(owner),
        json={"messages": [{"role": "user", "content": "直连测试"}]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["channel"]["kind"] == "direct"
    assert "非 Agent 内核" in body["channel"]["note"]
    assert body["reply"].startswith("[mock]")

    # 直连通道不做配额判定：额度设为 0 也能调用
    client.patch(
        "/api/admin/tenant", headers=auth_headers(owner), json={"monthly_token_limit": 1}
    )
    again = client.post(
        "/api/diagnostics/model/direct",
        headers=auth_headers(owner),
        json={"messages": [{"role": "user", "content": "再来一次"}]},
    )
    assert again.status_code == 200, again.text


def test_direct_channel_unavailable_without_upstream(client):
    owner = register_tenant(client, email="owner@direct-off.test", tenant_name="DirectOff")
    response = client.post(
        "/api/diagnostics/model/direct",
        headers=auth_headers(owner),
        json={"messages": [{"role": "user", "content": "没有配置上游"}]},
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
