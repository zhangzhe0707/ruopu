"""私有化形态（SALES_MODE=private）的初始化语义。

三条断言对应三种真实的失败方式：
  1. 未初始化时 `/meta` 必须说清楚——否则前端不显示初始化表单，装完根本进不去；
  2. 初始化只能做一次——否则任何人在已运行的系统上都能再开一个 owner；
  3. 初始化之后自助注册仍然关闭——否则「关注册」只是一句口号。

另外覆盖一个容易踩的联动：平台运营台身份是 saas 专用，若在 private 下仍被引导创建，
`/auth/bootstrap` 会因为「系统内已有用户」永久 403。所以 private 形态必须跳过它。
"""

from __future__ import annotations


def _bootstrap(client, email: str = "owner@corp.test", team: str = "示例团队"):
    return client.post(
        "/api/auth/bootstrap",
        json={
            "email": email,
            "password": "Passw0rd!2026",
            "display_name": "管理员",
            "tenant_name": team,
        },
    )


def test_meta_reports_uninitialized_before_bootstrap(private_client):
    body = private_client.get("/api/meta").json()
    assert body["sales_mode"] == "private"
    assert body["self_signup"] is False
    assert body["initialized"] is False


def test_bootstrap_creates_first_owner_then_refuses_second(private_client):
    created = _bootstrap(private_client)
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload["user"]["role"] == "owner"
    tenant_id = payload["tenant"]["id"]

    me = private_client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {payload['access_token']}"}
    )
    assert me.status_code == 200, me.text
    assert me.json()["tenant_id"] == tenant_id

    # 已初始化：`/meta` 翻转，重复初始化被拒
    assert private_client.get("/api/meta").json()["initialized"] is True
    again = _bootstrap(private_client, email="second@corp.test", team="第二个团队")
    assert again.status_code == 403, again.text


def test_registration_stays_closed_after_bootstrap(private_client):
    assert _bootstrap(private_client).status_code == 200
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


def test_private_mode_does_not_bootstrap_platform_operator(monkeypatch, tmp_path):
    """private 形态即使配了运营员变量，也不得在启动时创建任何用户。

    这是初始化可用性的前置条件：一旦启动就落一个运营员，`/auth/bootstrap`
    会一直认为「系统已完成初始化」，而那个运营员又登不进租户端。
    """

    from fastapi.testclient import TestClient

    from app.core import db
    from app.core.config import reload_settings
    from app.main import create_app
    from tests.conftest import _prepare

    _prepare(tmp_path, monkeypatch, "private")
    # _prepare 里已经 reload 过一次；这两个变量在它之后设置，所以要再读一次配置
    monkeypatch.setenv("PLATFORM_OPERATOR_EMAIL", "ops@corp.test")
    monkeypatch.setenv("PLATFORM_OPERATOR_PASSWORD", "Ops-Passw0rd!2026")
    reload_settings()
    db.reset_engine()

    with TestClient(create_app()) as client:
        meta = client.get("/api/meta").json()
        assert meta["initialized"] is False, "private 形态不应在启动时创建任何账号"
        assert _bootstrap(client).status_code == 200
