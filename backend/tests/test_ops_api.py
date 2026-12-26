"""平台运营接口验收：/ops 三条接口的权限、状态流转与隔离影响。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import reload_settings
from tests.conftest import auth_headers, register_tenant

OPERATOR_EMAIL = "ops@ruopu.internal"
OPERATOR_PASSWORD = "OpsPassw0rd!2026"


def _operator_client(monkeypatch) -> TestClient:
    monkeypatch.setenv("PLATFORM_OPERATOR_EMAIL", OPERATOR_EMAIL)
    monkeypatch.setenv("PLATFORM_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    reload_settings()

    from app.main import create_app

    return TestClient(create_app())


def _operator_headers(client: TestClient) -> dict:
    login = client.post("/api/auth/login", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_operator_console_lists_details_and_toggles_status(client, monkeypatch):
    acme = register_tenant(client, email="owner@acme.test", tenant_name="Acme")
    globex = register_tenant(client, email="owner@globex.test", tenant_name="Globex")

    with _operator_client(monkeypatch) as ops:
        headers = _operator_headers(ops)

        listing = ops.get("/api/ops/tenants", headers=headers)
        assert listing.status_code == 200, listing.text
        body = listing.json()
        assert body["total"] == 2
        slugs = {row["slug"] for row in body["items"]}
        assert slugs == {acme["tenant"]["slug"], globex["tenant"]["slug"]}
        # 内部运维租户不出现在运营列表里
        assert "ruopu-ops" not in slugs

        filtered = ops.get("/api/ops/tenants", headers=headers, params={"keyword": "Acme"})
        assert filtered.status_code == 200
        assert [row["name"] for row in filtered.json()["items"]] == ["Acme"]

        detail = ops.get(f"/api/ops/tenants/{acme['tenant']['id']}", headers=headers)
        assert detail.status_code == 200, detail.text
        row = detail.json()
        assert row["status"] == "active"
        assert row["plan"] == "standard"
        assert row["members"] == 1
        assert "documents" in row and "tokens_30d" in row and "roles" in row
        assert row["is_ops_tenant"] is False

        # 请求体里夹带套餐/隔离/品牌字段不应被采纳，只改 status
        suspended = ops.post(
            f"/api/ops/tenants/{acme['tenant']['id']}/status",
            headers=headers,
            json={"status": "suspended", "reason": "欠费演示", "plan": "enterprise", "is_dedicated": True, "branding": "{}"},
        )
        assert suspended.status_code == 200, suspended.text
        assert suspended.json()["status"] == "suspended"
        assert suspended.json()["plan"] == "standard"

        # 停用立即生效：该租户令牌被拦，其它租户不受影响
        blocked = ops.get("/api/auth/me", headers=auth_headers(acme))
        assert blocked.status_code == 403, blocked.text
        assert ops.get("/api/auth/me", headers=auth_headers(globex)).status_code == 200

        restored = ops.post(
            f"/api/ops/tenants/{acme['tenant']['id']}/status",
            headers=headers,
            json={"status": "active", "reason": "已恢复"},
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["status"] == "active"
        assert ops.get("/api/auth/me", headers=auth_headers(acme)).status_code == 200


def test_ordinary_owner_denied_on_all_ops_routes(client, monkeypatch):
    owner = register_tenant(client, email="owner@denied.test", tenant_name="Denied")

    with _operator_client(monkeypatch) as ops:
        headers = auth_headers(owner)
        listing = ops.get("/api/ops/tenants", headers=headers)
        detail = ops.get(f"/api/ops/tenants/{owner['tenant']['id']}", headers=headers)
        change = ops.post(
            f"/api/ops/tenants/{owner['tenant']['id']}/status",
            headers=headers,
            json={"status": "suspended"},
        )
        for response in (listing, detail, change):
            assert response.status_code == 403, response.text
            assert response.json()["error"]["code"] == "forbidden"


def test_ops_rejects_invalid_status_and_ops_tenant_mutation(client, monkeypatch):
    acme = register_tenant(client, email="owner@state.test", tenant_name="StateCheck")

    with _operator_client(monkeypatch) as ops:
        headers = _operator_headers(ops)
        invalid = ops.post(
            f"/api/ops/tenants/{acme['tenant']['id']}/status",
            headers=headers,
            json={"status": "deleted"},
        )
        assert invalid.status_code == 422, invalid.text

        listing = ops.get("/api/ops/tenants", headers=headers, params={"keyword": "ruopu-ops"})
        assert listing.status_code == 200
        assert listing.json()["items"] == []

        me = ops.get("/api/auth/me", headers=headers).json()
        ops_tenant_id = me["tenant_id"]
        blocked = ops.post(
            f"/api/ops/tenants/{ops_tenant_id}/status",
            headers=headers,
            json={"status": "suspended"},
        )
        assert blocked.status_code == 422, blocked.text
        assert "运维租户" in blocked.json()["error"]["message"]


def test_ops_requires_authentication(client, monkeypatch):
    with _operator_client(monkeypatch) as ops:
        assert ops.get("/api/ops/tenants").status_code == 401
