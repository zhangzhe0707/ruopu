"""对话链路验收：引用回显、多轮、重连去重、取消、工具审批恢复、通道标识。"""

from __future__ import annotations

from tests.conftest import auth_headers, register_tenant


def _chat(client, headers, title: str = "测试对话") -> str:
    response = client.post("/api/chat/sessions", headers=headers, json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_multi_turn_with_citations(client):
    owner = register_tenant(client, email="chat1@acme.test", tenant_name="CHAT1")
    headers = auth_headers(owner)
    client.post(
        "/api/knowledge/text",
        headers=headers,
        json={"title": "报销制度", "content": "差旅报销需在出差结束后 15 个工作日内提交，逾期需部门负责人审批。"},
    )
    chat_id = _chat(client, headers)

    first = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "报销多久内要提交？", "use_knowledge": True},
    )
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["citations"], payload
    assert payload["citations"][0]["title"] == "报销制度"
    assert "第" in payload["citations"][0]["citation"]
    assert payload["channel"] in {"dsh", "fallback", "stub"}

    second = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "那逾期怎么办？", "use_knowledge": True},
    )
    assert second.status_code == 200, second.text

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    assert len(detail["messages"]) == 4
    assert [m["seq"] for m in detail["messages"]] == [1, 2, 3, 4]
    assistant = [m for m in detail["messages"] if m["role"] == "assistant"]
    assert all(m["channel"] in {"dsh", "fallback", "stub"} for m in assistant)
    assert all(m["transport"] for m in assistant)


def test_reconnect_replay_has_no_duplicates(client):
    owner = register_tenant(client, email="chat2@acme.test", tenant_name="CHAT2")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)
    client.post(f"/api/chat/sessions/{chat_id}/messages", headers=headers, json={"content": "第一句", "use_knowledge": False})
    client.post(f"/api/chat/sessions/{chat_id}/messages", headers=headers, json={"content": "第二句", "use_knowledge": False})

    full = client.get(f"/api/chat/sessions/{chat_id}/events?after_seq=0", headers=headers).json()
    assert [m["seq"] for m in full] == [1, 2, 3, 4]

    resumed = client.get(f"/api/chat/sessions/{chat_id}/events?after_seq=2", headers=headers).json()
    assert [m["seq"] for m in resumed] == [3, 4]

    tail = client.get(f"/api/chat/sessions/{chat_id}/events?after_seq=4", headers=headers).json()
    assert tail == []


def test_cancel_idle_session_blocks_further_turns(client):
    owner = register_tenant(client, email="chat3@acme.test", tenant_name="CHAT3")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    cancelled = client.post(f"/api/chat/sessions/{chat_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["cancelled"] is False

    after = client.post(
        f"/api/chat/sessions/{chat_id}/messages", headers=headers, json={"content": "还能说话吗"}
    )
    assert after.status_code == 409, after.text


def test_tool_call_approval_interrupt_and_resume(client):
    owner = register_tenant(client, email="chat4@acme.test", tenant_name="CHAT4")
    headers = auth_headers(owner)
    client.post(
        "/api/skills",
        headers=headers,
        json={"key": "sandbox.run", "name": "脚本执行", "kind": "tool", "risk_level": "high", "handler": "sandbox.run"},
    )
    chat_id = _chat(client, headers)

    invoked = client.post(
        f"/api/chat/sessions/{chat_id}/tools",
        headers=headers,
        json={"key": "sandbox.run", "arguments": {"code": "print(1)"}},
    )
    assert invoked.status_code == 200, invoked.text
    payload = invoked.json()
    assert payload["status"] == "pending_approval"
    approval_id = payload["approval_id"]

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    tool_messages = [m for m in detail["messages"] if m["role"] == "tool"]
    assert tool_messages and tool_messages[-1]["status"] == "awaiting_approval"
    assert tool_messages[-1]["tool_events"][0]["approval_id"] == approval_id

    resumed = client.post(
        f"/api/chat/sessions/{chat_id}/resume",
        headers=headers,
        json={"approval_id": approval_id, "decision": "approved"},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "executed"

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    tool_messages = [m for m in detail["messages"] if m["role"] == "tool"]
    assert len(tool_messages) == 2
    assert tool_messages[-1]["status"] == "complete"


def test_channel_labels_present_for_every_reply(client):
    owner = register_tenant(client, email="chat5@acme.test", tenant_name="CHAT5")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)
    payload = client.post(
        f"/api/chat/sessions/{chat_id}/messages", headers=headers, json={"content": "你好", "use_knowledge": False}
    ).json()
    assert payload["channel"] in {"dsh", "fallback", "stub"}
    assert payload["transport"] in {"runtime", "gateway-fallback"}
    assert payload["messages"][-1]["channel"] == payload["channel"]

