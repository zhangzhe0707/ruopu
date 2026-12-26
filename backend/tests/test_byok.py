"""租户自带凭据（BYOK）的加密存储。

原实现只存「环境变量名」，给某个租户换 key 要改 compose 并重启 backend——
在 SaaS 自助开通的形态下这条路走不通。这里验的是改造成加密落库之后的三件事：
  1. 明文不落库、不回显、不进接口响应；
  2. 录入后立刻生效（不需要重启进程）；
  3. 主密钥不一致时如实报「无法解密」，而不是静默回落到平台通道装作没事。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core import credentials
from app.models.usage import TenantModelConfig
from app.services import model_gateway
from tests.conftest import auth_headers, register_tenant, tenant_session

BODY = {
    "base_url": "https://llm.example.test/v1",
    "model": "tenant-model",
    "embedding_model": "tenant-embed",
    "enabled": True,
}


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="BYOK 租户")
    return owner, auth_headers(owner)


def _row(tenant_id: str) -> TenantModelConfig:
    with tenant_session(tenant_id) as session:
        return session.scalars(
            select(TenantModelConfig).where(TenantModelConfig.tenant_id == tenant_id)
        ).one()


def test_credential_roundtrip_and_hint():
    token = credentials.encrypt_secret("sk-abcdefghijklmnop")
    assert token != "sk-abcdefghijklmnop"
    assert credentials.decrypt_secret(token) == "sk-abcdefghijklmnop"
    assert credentials.secret_hint("sk-abcdefghijklmnop") == "…mnop"
    # 篡改密文必须显式报错，而不是返回空串
    with pytest.raises(credentials.CredentialError):
        credentials.decrypt_secret(token[:-4] + "AAAA")


def test_api_key_is_encrypted_at_rest_and_never_returned(client):
    owner, headers = _tenant(client, "byok1@acme.test")
    plain = "sk-live-0123456789abcdef"

    saved = client.put("/api/admin/model-config", headers=headers, json={**BODY, "api_key": plain})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert plain not in saved.text, "接口响应里出现了明文密钥"
    assert body["secret_source"] == "encrypted"
    assert body["secret_hint"] == "…cdef"
    assert body["secret_present"] is True

    stored = _row(owner["tenant"]["id"])
    assert plain not in (stored.secret_ciphertext or "")
    assert credentials.decrypt_secret(stored.secret_ciphertext) == plain


def test_saved_key_takes_effect_without_restart(client):
    owner, headers = _tenant(client, "byok2@acme.test")
    client.put("/api/admin/model-config", headers=headers, json={**BODY, "api_key": "sk-tenant-xyz-9999"})

    with tenant_session(owner["tenant"]["id"]) as session:
        channel = model_gateway.resolve_channel(session)
    assert channel.kind == "tenant"
    assert channel.model == "tenant-model"
    assert channel.api_key == "sk-tenant-xyz-9999"


def test_omitting_key_keeps_existing_one(client):
    owner, headers = _tenant(client, "byok3@acme.test")
    client.put("/api/admin/model-config", headers=headers, json={**BODY, "api_key": "sk-keep-1234"})
    client.put("/api/admin/model-config", headers=headers, json={**BODY, "model": "tenant-model-2"})

    stored = _row(owner["tenant"]["id"])
    assert stored.model == "tenant-model-2"
    assert credentials.decrypt_secret(stored.secret_ciphertext) == "sk-keep-1234"


def test_clear_key_disables_enablement(client):
    owner, headers = _tenant(client, "byok4@acme.test")
    client.put("/api/admin/model-config", headers=headers, json={**BODY, "api_key": "sk-clear-5678"})

    # 清空密钥后仍然要求启用 → 必须拒绝，而不是留一条「已启用但没有密钥」的配置
    response = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={**BODY, "clear_api_key": True, "enabled": True},
    )
    assert response.status_code == 422, response.text

    disabled = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={**BODY, "clear_api_key": True, "enabled": False},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["secret_source"] == "none"
    assert _row(owner["tenant"]["id"]).secret_ciphertext == ""


def test_unknown_secret_fields_still_rejected(client):
    _, headers = _tenant(client, "byok5@acme.test")
    response = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={**BODY, "secret": "sk-should-be-rejected"},
    )
    assert response.status_code == 422, response.text


def test_unreadable_ciphertext_falls_back_and_reports(client, monkeypatch):
    """主密钥换了之后：不能静默用别人的/平台的 key 装作正常，必须报可读原因。"""

    owner, headers = _tenant(client, "byok6@acme.test")
    client.put("/api/admin/model-config", headers=headers, json={**BODY, "api_key": "sk-old-key-0000"})

    with tenant_session(owner["tenant"]["id"]) as session:
        row = session.scalars(
            select(TenantModelConfig).where(TenantModelConfig.tenant_id == owner["tenant"]["id"])
        ).one()
        row.secret_ciphertext = "gAAAAA-invalid-token"

    with tenant_session(owner["tenant"]["id"]) as session:
        channel = model_gateway.resolve_channel(session)
    assert channel.kind != "tenant"  # 解不开就不能当作可用凭据

    config = client.get("/api/admin/model-config", headers=headers)
    assert config.status_code == 200, config.text
    assert config.json()["secret_source"] == "unreadable"
    assert "无法解密" in config.json()["secret_error"]
