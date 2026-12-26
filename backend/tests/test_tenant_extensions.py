"""租户侧扩展验收：模型接入配置、密钥停用、租户字段扩展。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _login(client, email: str, password: str) -> dict:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _add_member(client, owner: dict, email: str, *, role: str = "member") -> dict:
    created = client.post(
        "/api/admin/members",
        headers=auth_headers(owner),
        json={"email": email, "role": role, "password": "MemberPassw0rd!"},
    )
    assert created.status_code == 200, created.text
    return {"Authorization": f"Bearer {_login(client, email, 'MemberPassw0rd!')['Authorization'].split(' ')[1]}"}


def test_model_config_roundtrip_and_effective_channel(client, monkeypatch):
    owner = register_tenant(client, email="owner@models.test", tenant_name="Models")
    headers = auth_headers(owner)

    initial = client.get("/api/admin/model-config", headers=headers)
    assert initial.status_code == 200, initial.text
    body = initial.json()
    assert body["base_url"] == "" and body["enabled"] is False
    assert body["secret_present"] is False
    assert body["effective_channel"]["kind"] == "stub"

    monkeypatch.setenv("ACME_MODEL_KEY", "sk-test-value")
    saved = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={
            "base_url": "https://llm.acme.test/v1/",
            "model": "acme-chat",
            "embedding_model": "acme-embed",
            "api_key_env": "ACME_MODEL_KEY",
            "enabled": True,
        },
    )
    assert saved.status_code == 200, saved.text
    payload = saved.json()
    assert payload["base_url"] == "https://llm.acme.test/v1"  # 末尾斜杠被规范化
    assert payload["api_key_env"] == "ACME_MODEL_KEY"
    assert payload["secret_present"] is True
    assert payload["effective_channel"]["kind"] == "tenant"
    # 响应里不得出现密钥内容
    assert "sk-test-value" not in saved.text

    again = client.get("/api/admin/model-config", headers=headers)
    assert again.status_code == 200
    assert again.json()["model"] == "acme-chat"
    assert "sk-test-value" not in again.text


def test_model_config_rejects_plaintext_secret_and_bad_values(client):
    owner = register_tenant(client, email="owner@badmodels.test", tenant_name="BadModels")
    headers = auth_headers(owner)

    # 契约变更（2026-11-26）：`api_key` 现在是**受支持**的字段——服务端加密后落库，
    # 「自助录入凭据」是 SaaS 形态的必要能力。真正要拒绝的是「把密钥塞进未声明字段」
    # 这类扩散路径，所以下面改成校验 `secret`。
    smuggled = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={"base_url": "https://x.test/v1", "model": "m", "api_key_env": "K", "secret": "sk-plain"},
    )
    assert smuggled.status_code == 422, smuggled.text

    bad_url = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={"base_url": "ftp://x.test", "model": "m", "api_key_env": "K"},
    )
    assert bad_url.status_code == 422

    bad_env = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={"base_url": "https://x.test/v1", "model": "m", "api_key_env": "9-bad-name"},
    )
    assert bad_env.status_code == 422

    incomplete = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={"base_url": "https://x.test/v1", "model": "", "api_key_env": "", "enabled": True},
    )
    assert incomplete.status_code == 422


def test_model_config_requires_admin(client):
    owner = register_tenant(client, email="owner@modelroles.test", tenant_name="ModelRoles")
    member_headers = _add_member(client, owner, "member@modelroles.test")

    assert client.get("/api/admin/model-config", headers=member_headers).status_code == 403
    assert (
        client.put(
            "/api/admin/model-config",
            headers=member_headers,
            json={"base_url": "https://x.test/v1", "model": "m", "api_key_env": "K"},
        ).status_code
        == 403
    )


def test_api_key_revoke_is_idempotent_and_scoped(client):
    owner = register_tenant(client, email="owner@keys.test", tenant_name="Keys")
    headers = auth_headers(owner)

    issued = client.post("/api/auth/api-keys", headers=headers, json={"name": "ci"})
    assert issued.status_code == 200, issued.text
    key_id = issued.json()["id"]
    secret = issued.json()["secret"]

    # 停用前可用
    assert client.get("/api/auth/me", headers={"X-API-Key": secret}).status_code == 200

    first = client.post(f"/api/auth/api-keys/{key_id}/revoke", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["revoked"] is True
    revoked_at = first.json()["revoked_at"]

    second = client.post(f"/api/auth/api-keys/{key_id}/revoke", headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["revoked_at"] == revoked_at

    # 停用后密钥立即失效
    assert client.get("/api/auth/me", headers={"X-API-Key": secret}).status_code == 401

    listed = client.get("/api/auth/api-keys", headers=headers).json()
    assert next(row for row in listed if row["id"] == key_id)["revoked"] is True

    # 其他成员不能停用别人的密钥（表现为 404，不暴露存在性）
    other = _add_member(client, owner, "other@keys.test")
    assert client.post(f"/api/auth/api-keys/{key_id}/revoke", headers=other).status_code == 404


def test_tenant_patch_extends_plan_isolation_and_branding(client):
    owner = register_tenant(client, email="owner@brand.test", tenant_name="Brand")
    headers = auth_headers(owner)

    patched = client.patch(
        "/api/admin/tenant",
        headers=headers,
        json={
            "plan": "enterprise",
            "is_dedicated": True,
            "branding": {"display_name": "Acme Agent", "support_email": "help@acme.test"},
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["plan"] == "enterprise"
    assert patched.json()["is_dedicated"] is True

    current = client.get("/api/admin/tenant", headers=headers)
    assert current.status_code == 200
    body = current.json()
    assert body["plan"] == "enterprise"
    assert body["is_dedicated"] is True
    assert body["branding"]["display_name"] == "Acme Agent"

    too_big = client.patch(
        "/api/admin/tenant",
        headers=headers,
        json={"branding": {"blob": "x" * 2100}},
    )
    assert too_big.status_code == 422

    member_headers = _add_member(client, owner, "member@brand.test")
    assert client.patch("/api/admin/tenant", headers=member_headers, json={"plan": "enterprise"}).status_code == 403
