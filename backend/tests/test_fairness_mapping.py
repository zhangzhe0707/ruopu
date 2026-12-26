"""公平性信号的后端映射：租户超限 429、超时 cancelled、输出超限 failed + 审计。"""

from __future__ import annotations

from sqlalchemy import select

from app.core import db
from app.models.extension import AuditLog
from app.models.runtime_turn import RuntimeTurn
from app.services import agent_client
from tests.conftest import admin_session, auth_headers, register_tenant, tenant_session


def _chat(client, headers, title: str = "公平性") -> str:
    response = client.post("/api/chat/sessions", headers=headers, json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _send(client, headers, chat_id: str, content: str = "你好"):
    return client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": content, "use_knowledge": False},
    )


def _turn_rows(tenant_id: str) -> list[RuntimeTurn]:
    with tenant_session(tenant_id) as session:
        return list(session.scalars(select(RuntimeTurn).where(RuntimeTurn.tenant_id == tenant_id)))


def test_tenant_busy_maps_to_429_and_marks_turn_failed(client, monkeypatch):
    owner = register_tenant(client, email="fa-busy@test.local", tenant_name="FA-Busy")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    def busy(*args, **kwargs):
        raise agent_client.TenantBusyError(
            "该租户同时进行的回合已达上限（2），请稍后重试",
            detail={"active": 2, "limit": 2},
        )

    monkeypatch.setattr("app.services.agent_client.run_turn", busy)

    response = _send(client, headers, chat_id)
    assert response.status_code == 429, response.text
    payload = response.json()
    assert payload["error"]["code"] == "tenant_busy"
    assert payload["error"]["detail"] == {"active": 2, "limit": 2}

    rows = _turn_rows(owner["tenant"]["id"])
    assert rows[0].status == "failed"
    assert "上限" in rows[0].error

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    roles = [item["role"] for item in detail["messages"]]
    assert roles == ["user"], "被拒绝的回合不应写助手消息"
    assert detail["messages"][0]["status"] == "failed"

    with admin_session() as session:
        logs = list(session.scalars(select(AuditLog).where(AuditLog.action == "chat.turn.rejected")))
    assert logs


def test_turn_timeout_maps_to_cancelled(client, monkeypatch):
    owner = register_tenant(client, email="fa-timeout@test.local", tenant_name="FA-Timeout")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    def timeout(*args, **kwargs):
        raise agent_client.TurnTimeoutError("回合超过 90000 毫秒上限被中止", detail={"timeout_ms": 90000})

    monkeypatch.setattr("app.services.agent_client.run_turn", timeout)

    body = _send(client, headers, chat_id).json()
    assert body["status"] == "cancelled"
    assert body["turn_status"] == "cancelled"
    assert "时限" in body["messages"][1]["error"]

    rows = _turn_rows(owner["tenant"]["id"])
    assert rows[0].status == "cancelled"
    assert rows[0].finished_at is not None


def test_output_limit_maps_to_failed_with_audit(client, monkeypatch):
    owner = register_tenant(client, email="fa-over@test.local", tenant_name="FA-Overflow")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    def overflow(*args, **kwargs):
        raise agent_client.OutputLimitError(
            "单回合输出超过 4194304 字节上限，已中止",
            detail={"bytes": 4200000, "limit": 4194304},
        )

    monkeypatch.setattr("app.services.agent_client.run_turn", overflow)

    body = _send(client, headers, chat_id).json()
    assert body["status"] == "failed"
    assert body["turn_status"] == "failed"
    assert "输出" in body["messages"][1]["error"]

    rows = _turn_rows(owner["tenant"]["id"])
    assert rows[0].status == "failed"
    with admin_session() as session:
        logs = list(session.scalars(select(AuditLog).where(AuditLog.action == "chat.turn.output_limit")))
    assert logs and "4194304" in logs[0].detail
