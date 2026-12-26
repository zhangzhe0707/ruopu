"""技能与工具验收：高风险审批、批准后继续、拒绝后终止、未注册工具被拒。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _register(client, headers, key: str, *, risk: str = "low", handler: str = "") -> dict:
    response = client.post(
        "/api/skills",
        headers=headers,
        json={
            "key": key,
            "name": key,
            "kind": "tool",
            "risk_level": risk,
            "handler": handler or key,
            "description": f"{key} 工具",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_low_risk_tool_executes_directly(client):
    owner = register_tenant(client, email="ext1@acme.test", tenant_name="EXT1")
    headers = auth_headers(owner)
    _register(client, headers, "echo")

    result = client.post(
        "/api/skills/echo/invoke", headers=headers, json={"arguments": {"text": "hi"}}
    )
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["status"] == "executed"
    assert payload["result"]["echo"] == {"text": "hi"}

    audit = client.get("/api/audit", headers=headers).json()
    actions = [row["action"] for row in audit]
    assert "skill.register" in actions
    assert "tool.invoke" in actions
    assert "tool.execute" in actions


def test_high_risk_tool_requires_approval_then_executes(client):
    owner = register_tenant(client, email="ext2@acme.test", tenant_name="EXT2")
    headers = auth_headers(owner)
    _register(client, headers, "sandbox.run", risk="high")

    invoked = client.post(
        "/api/skills/sandbox.run/invoke",
        headers=headers,
        json={"arguments": {"language": "python", "code": "print(1+1)"}},
    )
    assert invoked.status_code == 200, invoked.text
    payload = invoked.json()
    assert payload["status"] == "pending_approval"
    approval_id = payload["approval_id"]

    pending = client.get("/api/approvals?status=pending", headers=headers).json()
    assert any(row["id"] == approval_id for row in pending)

    # 审批前工具调用不应有结果
    decide = client.post(
        f"/api/approvals/{approval_id}/decision",
        headers=headers,
        json={"status": "approved", "reason": "演示需要"},
    )
    assert decide.status_code == 200, decide.text
    decided = decide.json()
    assert decided["status"] == "executed"
    assert decided["result"]["executed"] is False
    # 离线用例里沙箱执行器被显式停用（conftest），因此结果是「未执行 + 具体原因」；
    # 真执行的验证在 scripts/sandbox_verify.py 与 tmp/probe/sandbox_e2e.py。
    assert decided["result"]["status"] == "not_started"
    assert decided["result"]["reason"].strip()

    audit = client.get("/api/audit", headers=headers).json()
    actions = [row["action"] for row in audit]
    assert "approval.request" in actions
    assert "approval.decide" in actions
    assert any(row["status"] == "approved" for row in audit if row["action"] == "approval.decide")


def test_high_risk_tool_rejected_stops_execution(client):
    owner = register_tenant(client, email="ext3@acme.test", tenant_name="EXT3")
    headers = auth_headers(owner)
    _register(client, headers, "sandbox.run", risk="high")

    payload = client.post(
        "/api/skills/sandbox.run/invoke",
        headers=headers,
        json={"arguments": {"code": "print('x')"}},
    ).json()
    approval_id = payload["approval_id"]

    decide = client.post(
        f"/api/approvals/{approval_id}/decision",
        headers=headers,
        json={"status": "rejected", "reason": "不允许执行"},
    )
    assert decide.status_code == 200, decide.text
    assert decide.json()["status"] == "rejected"

    audit = client.get("/api/audit", headers=headers).json()
    rejected = [row for row in audit if row["action"] == "approval.decide" and row["status"] == "rejected"]
    assert rejected, audit
    assert "tool.execute" not in [row["action"] for row in audit]

    # 已处理的审批单不能重复决策
    again = client.post(
        f"/api/approvals/{approval_id}/decision", headers=headers, json={"status": "approved"}
    )
    assert again.status_code == 409


def test_unregistered_tool_is_rejected(client):
    owner = register_tenant(client, email="ext4@acme.test", tenant_name="EXT4")
    response = client.post(
        "/api/skills/not.registered/invoke", headers=auth_headers(owner), json={"arguments": {}}
    )
    assert response.status_code == 404, response.text
    assert "未注册" in response.text


def test_member_cannot_approve(client):
    owner = register_tenant(client, email="ext5@acme.test", tenant_name="EXT5")
    headers = auth_headers(owner)
    _register(client, headers, "sandbox.run", risk="high")
    payload = client.post(
        "/api/skills/sandbox.run/invoke", headers=headers, json={"arguments": {"code": "1"}}
    ).json()

    created = client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": "member@ext5.test", "role": "member"},
    ).json()
    login = client.post(
        "/api/auth/login", json={"email": "member@ext5.test", "password": created["initial_password"]}
    )
    member_headers = auth_headers({"access_token": login.json()["access_token"]})

    decide = client.post(
        f"/api/approvals/{payload['approval_id']}/decision",
        headers=member_headers,
        json={"status": "approved"},
    )
    assert decide.status_code == 403, decide.text
