"""系统测试（2026-12-02）缺陷回归：口令策略、登录防爆破、失败审计、文档入口。

对应缺陷单 DEF-01 / DEF-02 / DEF-03 / RISK-01。每条用例都从「外部可观察行为」
断言，不直接读私有函数——修复的验收标准是接口表现，而不是实现细节。
"""

from __future__ import annotations

from sqlalchemy import select

from tests.conftest import auth_headers, register_tenant


# ---------------------------------------------------------------- DEF-01
def test_member_creation_rejects_weak_passwords(client):
    owner = register_tenant(client, email="weak-owner@sec.test", tenant_name="SEC")
    headers = auth_headers(owner)

    # 报告里复现用的就是 123；另外三类覆盖「太短 / 常见词 / 纯数字 / 重复字符」
    for index, weak in enumerate(("123", "password", "12345678", "aaaaaaaa")):
        response = client.post(
            "/api/admin/members",
            headers=headers,
            json={"email": f"weak-{index}@sec.test", "role": "member", "password": weak},
        )
        assert response.status_code == 422, f"{weak} 不应被接受：{response.text}"
        assert "初始密码" in response.json()["error"]["message"]

    # 强口令仍然可创建、可登录：策略不能把正常路径一起堵死
    created = client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": "ok-member@sec.test", "role": "member", "password": "Strong-Pass-2026"},
    )
    assert created.status_code == 200, created.text
    login = client.post(
        "/api/auth/login", json={"email": "ok-member@sec.test", "password": "Strong-Pass-2026"}
    )
    assert login.status_code == 200, login.text

    # 不指定口令时由系统生成随机口令，同样必须能登录
    generated = client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": "auto-member@sec.test", "role": "member"},
    ).json()
    assert len(generated["initial_password"]) >= 8
    assert client.post(
        "/api/auth/login",
        json={"email": "auto-member@sec.test", "password": generated["initial_password"]},
    ).status_code == 200


def test_register_uses_same_policy(client):
    for index, weak in enumerate(("123", "12345678")):
        response = client.post(
            "/api/auth/register",
            json={
                "email": f"reg-{index}@sec.test",
                "password": weak,
                "tenant_name": "SEC-Reg",
            },
        )
        assert response.status_code == 422, response.text


def test_bootstrap_uses_same_policy(private_client):
    setup = private_client.post(
        "/api/auth/bootstrap",
        json={"email": "root@sec.test", "password": "123", "tenant_name": "SEC-Private"},
    )
    assert setup.status_code == 422, setup.text
    # 失败后系统仍未初始化：初始化入口没有被一次非法请求「用掉」
    assert private_client.get("/api/meta").json()["initialized"] is False


# ---------------------------------------------------------------- DEF-02
def test_login_is_rate_limited_after_repeated_failures(client, monkeypatch):
    owner = register_tenant(client, email="lock@sec.test", tenant_name="LOCK")
    from app.core.config import reload_settings

    # Settings 是冻结数据类，只能经环境变量重建；用 try/finally 保证还原，
    # 否则这一轮的低阈值会漏给后面的用例。
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    monkeypatch.setenv("LOGIN_LOCK_SECONDS", "600")
    reload_settings()
    try:
        for _ in range(3):
            bad = client.post(
                "/api/auth/login", json={"email": "lock@sec.test", "password": "wrong-pass-1"}
            )
            assert bad.status_code == 401, bad.text

        # 达到阈值后，即使口令正确也先被限速拦住
        blocked = client.post(
            "/api/auth/login", json={"email": "lock@sec.test", "password": owner["password"]}
        )
        assert blocked.status_code == 429, blocked.text
        assert blocked.json()["error"]["code"] == "rate_limited"
        assert int(blocked.headers["Retry-After"]) >= 1

        # 别的账号不受影响：限速是账号维度，不是「全站锁死」
        other = register_tenant(client, email="free@sec.test", tenant_name="FREE")
        assert client.post(
            "/api/auth/login", json={"email": "free@sec.test", "password": other["password"]}
        ).status_code == 200

        # 锁定到期后恢复正常（直接把过期时间拨到过去，避免用例真等 10 分钟）
        from app.core import db
        from app.models.login_attempt import LoginAttempt

        with db.session_scope() as session:
            for row in session.scalars(select(LoginAttempt)).all():
                row.locked_until = 0
                row.failures = 0
        assert client.post(
            "/api/auth/login", json={"email": "lock@sec.test", "password": owner["password"]}
        ).status_code == 200
    finally:
        monkeypatch.undo()
        reload_settings()


def test_unknown_account_is_throttled_the_same_way(client, monkeypatch):
    """不存在的账号也要能触发限速，否则 429 本身就是「账号存在」的枚举信号。"""

    from app.core.config import reload_settings

    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    reload_settings()
    try:
        for _ in range(2):
            assert client.post(
                "/api/auth/login", json={"email": "ghost@sec.test", "password": "wrong-pass-1"}
            ).status_code == 401
        blocked = client.post(
            "/api/auth/login", json={"email": "ghost@sec.test", "password": "wrong-pass-1"}
        )
        assert blocked.status_code == 429, blocked.text
    finally:
        monkeypatch.undo()
        reload_settings()


# ---------------------------------------------------------------- DEF-03
def test_failed_password_for_existing_account_is_audited(client):
    owner = register_tenant(client, email="audit-owner@sec.test", tenant_name="AUD")
    headers = auth_headers(owner)
    client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": "target@sec.test", "role": "member", "password": "Member-Pass-2026"},
    )

    for _ in range(2):
        assert client.post(
            "/api/auth/login", json={"email": "target@sec.test", "password": "wrong-pass-1"}
        ).status_code == 401

    rows = client.get("/api/audit", headers=headers, params={"q": "target@sec.test"}).json()
    failed = [row for row in rows if row["action"] == "auth.login" and row["status"] == "failed"]
    assert len(failed) >= 2, rows
    assert all("密码错误" in row["detail"] for row in failed)
    # 审计不得包含口令本身
    assert all("wrong-pass-1" not in row["detail"] for row in failed)

    # 成功登录仍然写 ok 记录，两种状态可区分
    assert client.post(
        "/api/auth/login", json={"email": "target@sec.test", "password": "Member-Pass-2026"}
    ).status_code == 200
    rows = client.get("/api/audit", headers=headers, params={"q": "target@sec.test"}).json()
    assert any(row["action"] == "auth.login" and row["status"] == "ok" for row in rows)


def test_unknown_account_attempts_recorded_in_login_attempts(client):
    client.post("/api/auth/login", json={"email": "nobody@sec.test", "password": "wrong-pass-1"})
    # 未知账号写不进租户审计（没有可归属的租户），留痕在 login_attempts：
    # 只存账号哈希与 IP，既保留取证线索，也不向任何租户暴露「谁试过哪个邮箱」。
    from app.core import db
    from app.models.login_attempt import LoginAttempt
    from app.services.login_guard import account_subject

    with db.session_scope() as session:
        row = session.scalars(
            select(LoginAttempt).where(
                LoginAttempt.scope == "account",
                LoginAttempt.subject == account_subject("nobody@sec.test"),
            )
        ).first()
        assert row is not None
        assert row.failures >= 1
        # 落库内容不含邮箱明文
        assert "nobody@sec.test" not in row.subject


# ---------------------------------------------------------------- RISK-01
def test_private_deployment_hides_api_docs(private_client):
    assert private_client.get("/api/docs").status_code == 404
    assert private_client.get("/api/openapi.json").status_code == 404
    assert private_client.get("/api/redoc").status_code == 404
    assert "docs" not in private_client.get("/").json()


def test_saas_deployment_keeps_api_docs(client):
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").status_code == 200


# ---------------------------------------------------------------- 观察项
def test_chat_rejects_oversized_message(client):
    owner = register_tenant(client, email="long@sec.test", tenant_name="LONG")
    headers = auth_headers(owner)
    chat = client.post("/api/chat/sessions", headers=headers, json={"title": "超长"}).json()
    response = client.post(
        f"/api/chat/sessions/{chat['id']}/messages",
        headers=headers,
        json={"content": "长" * 8001},
    )
    assert response.status_code == 422, response.text
    assert "消息过长" in response.json()["error"]["message"]
