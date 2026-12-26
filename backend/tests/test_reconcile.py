"""对账验收：悬挂回合收敛、不误伤进行中回合、幂等、租户隔离、权限、查询分页。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.core import db
from app.core.security import new_id
from app.models.conversation import ChatMessage
from app.models.extension import AuditLog
from app.models.runtime_turn import RuntimeTurn
from app.services import reconcile, runtime_turns as turn_service
from tests.conftest import admin_session, auth_headers, register_tenant, tenant_session

REASON = "回合在执行中中断（运行时重启或进程崩溃），请重试"


def _chat(client, headers, title: str = "对账会话") -> str:
    response = client.post("/api/chat/sessions", headers=headers, json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _seed_turn(tenant_id: str, chat_id: str, *, age_seconds: int, status: str = "running") -> str:
    """造一个未终态回合 + 一条 pending 用户消息，心跳时间可控。"""

    with tenant_session(tenant_id) as session:
        row = turn_service.start(session, tenant_id=tenant_id, session_id=chat_id, user_id="usr_probe")
        stamp = turn_service.now_naive() - timedelta(seconds=age_seconds)
        row.status = status
        row.started_at = stamp
        row.heartbeat_at = stamp
        session.add(
            ChatMessage(
                id=new_id("msg"),
                tenant_id=tenant_id,
                session_id=chat_id,
                seq=1,
                role="user",
                content="这一轮会中断",
                channel="",
                transport="",
                citations="[]",
                tool_events="[]",
                status="pending",
            )
        )
        session.commit()
        return row.turn_id


def _turn_row(turn_id: str) -> RuntimeTurn:
    with admin_session() as session:
        return session.get(RuntimeTurn, turn_id)


def _messages(chat_id: str) -> list[ChatMessage]:
    with admin_session() as session:
        return list(
            session.scalars(
                select(ChatMessage).where(ChatMessage.session_id == chat_id).order_by(ChatMessage.seq)
            )
        )


def test_reconcile_marks_stale_turn_failed_and_adds_placeholder(client):
    owner = register_tenant(client, email="rc-ok@test.local", tenant_name="RC-Ok")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    chat_id = _chat(client, headers)
    turn_id = _seed_turn(tenant_id, chat_id, age_seconds=600)

    response = client.post("/api/runtime/reconcile", headers=headers, json={"threshold_seconds": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reconciled"] == 1
    assert body["turn_ids"] == [turn_id]

    row = _turn_row(turn_id)
    assert row.status == "failed"
    assert row.error == REASON
    assert row.finished_at is not None

    messages = _messages(chat_id)
    assert [item.role for item in messages] == ["user", "assistant"]
    assert messages[0].status == "failed", "悬挂的用户消息不应继续显示为进行中"
    assert messages[1].status == "failed"
    assert messages[1].error == REASON
    assert messages[1].seq == 2

    with admin_session() as session:
        logs = list(session.scalars(select(AuditLog).where(AuditLog.action == "runtime.reconcile")))
    assert logs and str(logs[0].tenant_id) == tenant_id
    assert "turns" in logs[0].detail


def test_reconcile_does_not_touch_in_flight_turn(client):
    owner = register_tenant(client, email="rc-live@test.local", tenant_name="RC-Live")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    chat_id = _chat(client, headers)
    turn_id = _seed_turn(tenant_id, chat_id, age_seconds=0)

    response = client.post("/api/runtime/reconcile", headers=headers, json={"threshold_seconds": 60})
    assert response.status_code == 200
    assert response.json()["reconciled"] == 0, "心跳新鲜的回合不能被当成悬挂"
    assert _turn_row(turn_id).status == "running"


def test_reconcile_is_idempotent(client):
    owner = register_tenant(client, email="rc-twice@test.local", tenant_name="RC-Twice")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)
    _seed_turn(owner["tenant"]["id"], chat_id, age_seconds=600)

    first = client.post("/api/runtime/reconcile", headers=headers, json={"threshold_seconds": 1}).json()
    second = client.post("/api/runtime/reconcile", headers=headers, json={"threshold_seconds": 1}).json()
    assert first["reconciled"] == 1
    assert second["reconciled"] == 0
    assert len(_messages(chat_id)) == 2, "重复对账不得堆占位消息"


def test_reconcile_is_scoped_to_current_tenant(client):
    acme = register_tenant(client, email="rc-a@test.local", tenant_name="RC-A")
    globex = register_tenant(client, email="rc-b@test.local", tenant_name="RC-B")
    acme_headers = auth_headers(acme)
    globex_headers = auth_headers(globex)

    acme_chat = _chat(client, acme_headers, "A 的会话")
    globex_chat = _chat(client, globex_headers, "B 的会话")
    acme_turn = _seed_turn(acme["tenant"]["id"], acme_chat, age_seconds=600)
    globex_turn = _seed_turn(globex["tenant"]["id"], globex_chat, age_seconds=600)

    body = client.post("/api/runtime/reconcile", headers=acme_headers, json={"threshold_seconds": 1}).json()
    assert body["turn_ids"] == [acme_turn]
    assert _turn_row(acme_turn).status == "failed"
    assert _turn_row(globex_turn).status == "running", "不得跨租户对账"


def test_member_cannot_reconcile(client):
    owner = register_tenant(client, email="rc-owner@test.local", tenant_name="RC-Perm")
    owner_headers = auth_headers(owner)
    created = client.post(
        "/api/admin/members",
        headers=owner_headers,
        json={"email": "rc-member@test.local", "role": "member", "display_name": "member", "password": "Passw0rd!"},
    )
    assert created.status_code == 200, created.text
    login = client.post(
        "/api/auth/login",
        json={"email": "rc-member@test.local", "password": "Passw0rd!"},
    )
    assert login.status_code == 200, login.text
    member_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = client.post("/api/runtime/reconcile", headers=member_headers, json={"threshold_seconds": 1})
    assert response.status_code == 403


def test_runtime_turns_list_is_paginated_and_scoped(client):
    acme = register_tenant(client, email="rc-list-a@test.local", tenant_name="RC-List-A")
    globex = register_tenant(client, email="rc-list-b@test.local", tenant_name="RC-List-B")
    headers = auth_headers(acme)
    tenant_id = acme["tenant"]["id"]
    for index in range(3):
        chat_id = _chat(client, headers, f"会话 {index}")
        _seed_turn(tenant_id, chat_id, age_seconds=10 + index)
    other_chat = _chat(client, auth_headers(globex), "B 的会话")
    _seed_turn(globex["tenant"]["id"], other_chat, age_seconds=10)

    first = client.get("/api/runtime/turns?page=1&page_size=2", headers=headers)
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["total"] == 3
    assert len(payload["items"]) == 2
    assert all(item["tenant_id"] == tenant_id for item in payload["items"])

    second = client.get("/api/runtime/turns?page=2&page_size=2", headers=headers).json()
    assert len(second["items"]) == 1

    filtered = client.get("/api/runtime/turns?status=running", headers=headers).json()
    assert filtered["total"] == 3
    invalid = client.get("/api/runtime/turns?status=nonsense", headers=headers)
    assert invalid.status_code == 422


def test_reconcile_all_covers_multiple_tenants(client):
    acme = register_tenant(client, email="rc-all-a@test.local", tenant_name="RC-All-A")
    globex = register_tenant(client, email="rc-all-b@test.local", tenant_name="RC-All-B")
    acme_chat = _chat(client, auth_headers(acme), "A")
    globex_chat = _chat(client, auth_headers(globex), "B")
    left = _seed_turn(acme["tenant"]["id"], acme_chat, age_seconds=600)
    right = _seed_turn(globex["tenant"]["id"], globex_chat, age_seconds=600)

    with db.session_scope() as session:
        summary = reconcile.reconcile_all(session, threshold_seconds=1)

    assert summary["tenants"] == 2
    assert summary["reconciled"] == 2
    assert summary["placeholders"] == 2
    assert _turn_row(left).status == "failed"
    assert _turn_row(right).status == "failed"
