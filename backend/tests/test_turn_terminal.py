"""回合权威状态验收：终态落库、失败原因、取消、心跳、turn_id 贯穿。"""

from __future__ import annotations

import pytest

from app.core import db
from app.services import runtime_turns as turn_service
from tests.conftest import auth_headers, register_tenant, tenant_session

INTERNAL_TOKEN = "test-internal-token"


def _chat(client, headers, title: str = "回合终态") -> str:
    response = client.post("/api/chat/sessions", headers=headers, json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _turns(tenant_id: str) -> list[dict]:
    from app.models.runtime_turn import RuntimeTurn

    with tenant_session(tenant_id) as session:
        rows = list(session.query(RuntimeTurn).filter(RuntimeTurn.tenant_id == tenant_id).all())
        return [
            {
                "turn_id": row.turn_id,
                "status": row.status,
                "error": row.error,
                "started": row.started_at,
                "heartbeat": row.heartbeat_at,
                "finished": row.finished_at,
            }
            for row in rows
        ]


def _send(client, headers, chat_id: str, content: str = "你好"):
    return client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": content, "use_knowledge": False},
    )


def test_successful_turn_lands_completed_and_carries_turn_id(client, monkeypatch):
    owner = register_tenant(client, email="tt-ok@test.local", tenant_name="TT-Ok")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)
    seen: dict[str, str | None] = {}

    def fake_run_turn(
        session, prompt, *, agent_key="default", title="任务执行", turn_id=None, chat_session_id=None
    ):
        from app.services.agent_client import TurnResult

        seen["turn_id"] = turn_id
        seen["chat_session_id"] = chat_session_id
        return TurnResult(reply="这是回答", executor="runtime", session_id="ses_fake")

    monkeypatch.setattr("app.services.agent_client.run_turn", fake_run_turn)

    response = _send(client, headers, chat_id)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["turn_status"] == "completed"
    assert body["turn_id"]
    assert seen["turn_id"] == body["turn_id"], "turn_id 必须原样传给运行时"
    assert seen["chat_session_id"] == chat_id, "平台任务号必须随回合传给模型计量链路"
    assert body["status"] == "complete"

    rows = _turns(owner["tenant"]["id"])
    assert len(rows) == 1
    assert rows[0]["status"] == "completed"
    assert rows[0]["started"] is not None
    assert rows[0]["finished"] is not None
    assert rows[0]["error"] == ""

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    pairs = [(item["role"], item["status"]) for item in detail["messages"]]
    assert ("user", "complete") in pairs, "回合终结后用户消息不应停在 pending"
    assert ("assistant", "complete") in pairs


def test_turn_failure_lands_failed_with_readable_reason(client, monkeypatch):
    owner = register_tenant(client, email="tt-fail@test.local", tenant_name="TT-Fail")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    def boom(*args, **kwargs):
        raise RuntimeError("上游模型返回 500，本次未扣减配额")

    monkeypatch.setattr("app.services.agent_client.run_turn", boom)

    response = _send(client, headers, chat_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "failed"
    assert body["turn_status"] == "failed"

    rows = _turns(owner["tenant"]["id"])
    assert rows[0]["status"] == "failed"
    assert "上游模型返回 500" in rows[0]["error"]
    assert rows[0]["finished"] is not None

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    assistant = [item for item in detail["messages"] if item["role"] == "assistant"][0]
    assert assistant["status"] == "failed"
    assert "上游模型返回 500" in assistant["error"]
    user = [item for item in detail["messages"] if item["role"] == "user"][0]
    assert user["status"] == "failed"


def test_turn_cancelled_lands_cancelled(client, monkeypatch):
    owner = register_tenant(client, email="tt-cancel@test.local", tenant_name="TT-Cancel")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    def cancel_then_return(
        session, prompt, *, agent_key="default", title="任务执行", turn_id=None, chat_session_id=None
    ):
        from app.services import chat as chat_service
        from app.services.agent_client import TurnResult

        chat_service.cancel(session, chat_id)
        return TurnResult(reply="部分结果", executor="runtime")

    monkeypatch.setattr("app.services.agent_client.run_turn", cancel_then_return)

    response = _send(client, headers, chat_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["turn_status"] == "cancelled"

    rows = _turns(owner["tenant"]["id"])
    assert rows[0]["status"] == "cancelled"
    assert rows[0]["error"], "取消也要给出可读原因"


def test_fallback_success_is_marked_degraded(client, monkeypatch):
    owner = register_tenant(client, email="tt-fb@test.local", tenant_name="TT-Fallback")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    def fallback_run(
        session, prompt, *, agent_key="default", title="任务执行", turn_id=None, chat_session_id=None
    ):
        from app.services.agent_client import TurnResult

        return TurnResult(reply="兜底回答", executor="gateway-fallback", note="运行时不可用（ConnectError）")

    monkeypatch.setattr("app.services.agent_client.run_turn", fallback_run)

    body = _send(client, headers, chat_id).json()
    assert body["status"] == "complete"
    assert body["turn_status"] == "completed"
    assert "回落" in body["messages"][1]["error"], "回落必须可辨识，不能与正常 DSH 回合同状态"

    rows = _turns(owner["tenant"]["id"])
    assert rows[0]["status"] == "completed"
    assert "回落" in rows[0]["error"]


def test_heartbeat_requires_internal_token_and_tenant(client):
    owner = register_tenant(client, email="tt-beat@test.local", tenant_name="TT-Beat")
    tenant_id = owner["tenant"]["id"]

    with tenant_session(tenant_id) as session:
        row = turn_service.start(session, tenant_id=tenant_id, session_id="chs_probe", user_id="usr_probe")
        session.commit()
        turn_id = row.turn_id

    url = f"/api/internal/runtime/turns/{turn_id}/heartbeat"
    assert client.post(url).status_code == 401
    assert client.post(url, headers={"X-Internal-Token": INTERNAL_TOKEN}).status_code == 401, "缺租户头也拒绝"
    assert (
        client.post(url, headers={"X-Internal-Token": INTERNAL_TOKEN, "X-Tenant-Id": "ten_other"}).status_code
        == 404
    ), "租户不匹配应返回 404 而不是泄露存在性"

    ok = client.post(url, headers={"X-Internal-Token": INTERNAL_TOKEN, "X-Tenant-Id": tenant_id})
    assert ok.status_code == 200, ok.text
    payload = ok.json()
    assert payload["ok"] is True
    assert payload["status"] == "running"
    assert payload["heartbeat_at"]

    rows = _turns(tenant_id)
    assert rows[0]["heartbeat"] is not None

    # 终态行不得被心跳重新拉回 running
    with tenant_session(tenant_id) as session:
        turn_service.finish(session, turn_id, tenant_id=tenant_id, status="completed")
        session.commit()
    again = client.post(url, headers={"X-Internal-Token": INTERNAL_TOKEN, "X-Tenant-Id": tenant_id})
    assert again.status_code == 200
    assert again.json()["status"] == "completed"
