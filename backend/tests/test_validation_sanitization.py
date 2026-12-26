"""422 响应只回字段定位，不回显请求体中的凭据。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def test_validation_error_does_not_echo_unknown_secret(client):
    owner = register_tenant(client, email="sanitize@acme.test", tenant_name="脱敏租户")
    headers = auth_headers(owner)
    raw_secret = "sk-this-must-never-come-back-123456"
    response = client.put(
        "/api/admin/model-config",
        headers=headers,
        json={
            "base_url": "https://example.test/v1",
            "model": "m",
            "api_key_env": "K",
            "secret": raw_secret,
        },
    )
    assert response.status_code == 422, response.text
    assert raw_secret not in response.text
    detail = response.json()["detail"]
    assert detail
    assert detail[0]["loc"] == ["body", "secret"]
    assert set(detail[0]) == {"type", "loc", "msg"}
    assert "ctx" not in detail[0] and "input" not in detail[0]


def test_validation_error_keeps_frontend_field_mapping(client):
    owner = register_tenant(client, email="sanitize2@acme.test", tenant_name="脱敏租户2")
    response = client.patch(
        "/api/admin/tenant",
        headers=auth_headers(owner),
        json={"rpm_limit": "not-a-number"},
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"][0]
    assert detail["loc"][-1] == "rpm_limit"
    assert detail["type"].startswith("int")
    assert detail["msg"]
