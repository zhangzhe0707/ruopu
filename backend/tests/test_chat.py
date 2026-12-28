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


def test_task_usage_and_cost_are_aggregated_per_chat_session(client):
    """聊天页与任务页的费用来自同一份任务级用量，不再显示固定占位符。"""

    owner = register_tenant(client, email="chat-cost@acme.test", tenant_name="CHATCOST")
    headers = auth_headers(owner)
    price = client.post(
        "/api/billing/prices",
        headers=headers,
        json={"model": "ruopu-stub", "input_price_per_1k": 1.0, "output_price_per_1k": 2.0},
    )
    assert price.status_code == 200, price.text
    chat_id = _chat(client, headers, "费用归集")
    other_id = _chat(client, headers, "无用量任务")

    sent = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "说明一下报销期限", "use_knowledge": False},
    )
    assert sent.status_code == 200, sent.text
    usage = sent.json()["usage"]
    assert usage["requests"] == 1
    assert usage["total_tokens"] > 0
    assert usage["priced"] is True
    assert usage["cost"] > 0

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    assert detail["usage"] == usage
    listing = client.get("/api/chat/sessions", headers=headers).json()
    rows = {item["id"]: item for item in listing}
    assert rows[chat_id]["usage"] == usage
    assert rows[other_id]["usage"]["total_tokens"] == 0


def test_turn_skips_model_when_request_deadline_exceeded(client, monkeypatch):
    """请求在进入模型前已等待超过上限（典型：数据库冻结后恢复）：不再调用模型。"""

    from app.services import agent_client, chat as chat_service

    owner = register_tenant(client, email="chat-deadline@acme.test", tenant_name="DEADLINE")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers, "截止时间")

    called = {"run_turn": 0}

    def _should_not_run(*args, **kwargs):
        called["run_turn"] += 1
        raise AssertionError("超过截止时间后不应再调用模型")

    monkeypatch.setattr(agent_client, "run_turn", _should_not_run)

    ticks = iter([1000.0, 1000.0 + 999.0])
    monkeypatch.setattr(chat_service, "_monotonic", lambda: next(ticks, 9999.0))

    response = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "截止时间之后的一问", "use_knowledge": False},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["turn_status"] == "failed"
    assert called["run_turn"] == 0
    last = body["messages"][-1]
    assert last["role"] == "assistant"
    assert last["status"] == "failed"
    assert "未执行" in (last["error"] or "")
