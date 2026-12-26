"""平台运营身份验收。

覆盖：
1. 环境变量引导创建运维租户与运营员；运营员可访问跨租户接口
2. 普通租户 owner 访问跨租户接口被拒（403）
3. 运营员不因身份获得租户内权限（隔离未被放宽）
4. 租户停用后，令牌、API Key、登录三条入口都被拦截（403）
5. 恢复后原令牌可直接继续使用，无需重新登录
6. 成员接口不能分配 platform_operator 角色
"""

from __future__ import annotations

from fastapi import Depends
from fastapi.testclient import TestClient

from app.api.deps import require_platform_operator
from app.core import db
from app.core.config import reload_settings
from app.models.tenant import Tenant
from tests.conftest import admin_session, auth_headers, register_tenant

OPERATOR_EMAIL = "ops@ruopu.internal"
OPERATOR_PASSWORD = "OpsPassw0rd!2026"


def _app_with_ops_probe():
    """在主应用上挂一个仅用于验证跨租户依赖的探针路由。

    真正的 /ops 三条接口在下一步实现；本步验证的是「角色 + 运维租户」双重校验本身。
    """

    from app.main import create_app

    app = create_app()

    @app.get("/api/ops/probe")
    def ops_probe(principal=Depends(require_platform_operator)) -> dict:
        return {"ok": True, "slug": principal.tenant.slug, "role": principal.role}

    return app


def _configure_operator(monkeypatch) -> None:
    monkeypatch.setenv("PLATFORM_OPERATOR_EMAIL", OPERATOR_EMAIL)
    monkeypatch.setenv("PLATFORM_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    reload_settings()


def test_operator_bootstrapped_and_scoped_to_ops_tenant(client, monkeypatch):
    owner = register_tenant(client, email="owner@acme.test", tenant_name="Acme")
    _configure_operator(monkeypatch)

    with TestClient(_app_with_ops_probe()) as ops_client:
        login = ops_client.post(
            "/api/auth/login",
            json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD},
        )
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        bearer = {"Authorization": f"Bearer {token}"}

        me = ops_client.get("/api/auth/me", headers=bearer)
        assert me.status_code == 200, me.text
        assert me.json()["role"] == "platform_operator"
        assert me.json()["tenant_slug"] == "ruopu-ops"

        allowed = ops_client.get("/api/ops/probe", headers=bearer)
        assert allowed.status_code == 200, allowed.text
        assert allowed.json() == {"ok": True, "slug": "ruopu-ops", "role": "platform_operator"}

        # 普通租户 owner 不得进入跨租户接口
        denied = ops_client.get("/api/ops/probe", headers=auth_headers(owner))
        assert denied.status_code == 403, denied.text
        assert denied.json()["error"]["code"] == "forbidden"

        # 运营员身份不带来租户内权限：租户接口仍要求 member 及以上
        tenant_side = ops_client.get("/api/admin/members", headers=bearer)
        assert tenant_side.status_code == 403, tenant_side.text


def test_operator_bootstrap_is_idempotent(client, monkeypatch):
    _configure_operator(monkeypatch)

    with TestClient(_app_with_ops_probe()) as ops_client:
        first = ops_client.post("/api/auth/login", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD})
        assert first.status_code == 200, first.text

    # 再次启动不应重复建租户或重置口令
    with TestClient(_app_with_ops_probe()) as ops_client:
        second = ops_client.post("/api/auth/login", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD})
        assert second.status_code == 200, second.text

    from app.services.platform_ops import OPS_TENANT_SLUG
    from app.repositories import tenants as tenants_repo

    with admin_session() as session:
        assert tenants_repo.get_by_slug(session, OPS_TENANT_SLUG) is not None


def test_suspended_tenant_blocks_token_api_key_and_login_then_restores(client):
    owner = register_tenant(client, email="owner@suspend.test", tenant_name="Suspendable")
    tenant_id = owner["tenant"]["id"]

    issued = client.post("/api/auth/api-keys", headers=auth_headers(owner), json={"name": "ci"})
    assert issued.status_code == 200, issued.text
    secret = issued.json()["secret"]

    with admin_session() as session:
        tenant = session.get(Tenant, tenant_id)
        tenant.status = "suspended"
        session.flush()

    blocked_token = client.get("/api/auth/me", headers=auth_headers(owner))
    assert blocked_token.status_code == 403, blocked_token.text
    assert blocked_token.json()["error"]["code"] == "forbidden"

    blocked_key = client.get("/api/auth/me", headers={"X-API-Key": secret})
    assert blocked_key.status_code == 403, blocked_key.text

    blocked_login = client.post(
        "/api/auth/login",
        json={"email": owner["email"], "password": owner["password"]},
    )
    assert blocked_login.status_code == 403, blocked_login.text

    # 恢复后原令牌可直接使用，不需要重新登录
    with admin_session() as session:
        tenant = session.get(Tenant, tenant_id)
        tenant.status = "active"
        session.flush()

    resumed = client.get("/api/auth/me", headers=auth_headers(owner))
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["tenant_id"] == tenant_id

    resumed_key = client.get("/api/auth/me", headers={"X-API-Key": secret})
    assert resumed_key.status_code == 200, resumed_key.text


def test_member_endpoint_cannot_assign_platform_operator(client):
    owner = register_tenant(client, email="owner@roles.test", tenant_name="Roles")

    created = client.post(
        "/api/admin/members",
        headers=auth_headers(owner),
        json={"email": "sneaky@roles.test", "role": "platform_operator"},
    )
    assert created.status_code == 422, created.text
    assert "平台运营" in created.json()["error"]["message"]

    members = client.get("/api/admin/members", headers=auth_headers(owner))
    assert members.status_code == 200
    assert all(row["role"] != "platform_operator" for row in members.json())
