"""租户隔离验收：跨租户读取、越权修改、私有化拒注册。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def test_cross_tenant_read_is_blocked(client):
    """A 租户的成员列表与租户信息里不得出现 B 租户的任何数据。"""

    acme = register_tenant(client, email="owner@acme.test", tenant_name="Acme")
    globex = register_tenant(client, email="owner@globex.test", tenant_name="Globex")

    acme_members = client.get("/api/admin/members", headers=auth_headers(acme))
    assert acme_members.status_code == 200, acme_members.text
    emails = {row["email"] for row in acme_members.json()}
    assert emails == {"owner@acme.test"}
    assert "owner@globex.test" not in emails

    globex_members = client.get("/api/admin/members", headers=auth_headers(globex))
    assert {row["email"] for row in globex_members.json()} == {"owner@globex.test"}

    # 租户设置各自独立
    acme_tenant = client.get("/api/admin/tenant", headers=auth_headers(acme)).json()
    globex_tenant = client.get("/api/admin/tenant", headers=auth_headers(globex)).json()
    assert acme_tenant["id"] != globex_tenant["id"]
    assert acme_tenant["slug"] != globex_tenant["slug"]

    # 用 A 的令牌去改 B 的成员：B 的成员 id 在 A 的上下文里必须查不到
    globex_member_id = client.get("/api/admin/members", headers=auth_headers(globex)).json()[0]["id"]
    response = client.patch(
        f"/api/admin/members/{globex_member_id}",
        headers=auth_headers(acme),
        json={"role": "member"},
    )
    assert response.status_code == 404, response.text


def test_member_role_cannot_modify_tenant(client):
    """member 角色不得修改租户设置或提升他人角色。"""

    owner = register_tenant(client, email="owner@acme.test", tenant_name="Acme")
    created = client.post(
        "/api/admin/members",
        headers=auth_headers(owner),
        json={"email": "member@acme.test", "role": "member"},
    )
    assert created.status_code == 200, created.text
    initial_password = created.json()["initial_password"]

    login = client.post(
        "/api/auth/login",
        json={"email": "member@acme.test", "password": initial_password},
    )
    assert login.status_code == 200, login.text
    member_headers = auth_headers({"access_token": login.json()["access_token"]})

    patch_tenant = client.patch(
        "/api/admin/tenant",
        headers=member_headers,
        json={"monthly_token_limit": 999999999},
    )
    assert patch_tenant.status_code == 403, patch_tenant.text

    add_admin = client.post(
        "/api/admin/members",
        headers=member_headers,
        json={"email": "sneaky@acme.test", "role": "admin"},
    )
    assert add_admin.status_code == 403, add_admin.text

    self_promote = client.patch(
        f"/api/admin/members/{created.json()['id']}",
        headers=member_headers,
        json={"role": "owner"},
    )
    assert self_promote.status_code == 403, self_promote.text

    # 只读接口对 member 开放
    assert client.get("/api/admin/members", headers=member_headers).status_code == 200


def test_private_mode_rejects_registration(private_client):
    """private 模式关闭自助注册，仅允许一次引导初始化。"""

    rejected = private_client.post(
        "/api/auth/register",
        json={
            "email": "anyone@example.test",
            "password": "Passw0rd!",
            "display_name": "anyone",
            "tenant_name": "Any",
        },
    )
    assert rejected.status_code == 403, rejected.text
    assert "私有化" in rejected.text

    bootstrap = private_client.post(
        "/api/auth/bootstrap",
        json={
            "email": "admin@corp.test",
            "password": "Passw0rd!",
            "display_name": "管理员",
            "tenant_name": "Corp",
        },
    )
    assert bootstrap.status_code == 200, bootstrap.text

    again = private_client.post(
        "/api/auth/bootstrap",
        json={
            "email": "second@corp.test",
            "password": "Passw0rd!",
            "display_name": "第二人",
            "tenant_name": "Corp2",
        },
    )
    assert again.status_code == 403, again.text

    # 引导后可正常登录
    login = private_client.post(
        "/api/auth/login", json={"email": "admin@corp.test", "password": "Passw0rd!"}
    )
    assert login.status_code == 200, login.text
    me = private_client.get("/api/auth/me", headers=auth_headers({"access_token": login.json()["access_token"]}))
    assert me.status_code == 200
    assert me.json()["sales_mode"] == "private"

