"""端到端测试（2026-12-03 第三轮）两条缺陷的回归：DEF-05 / DEF-07。

DEF-05：成员额度用尽时接口返回 200 + turn_status=failed，调用方会把拒绝当成功。
DEF-07：8MB 文档入库在 async 路由里同步执行，占住事件循环 30 秒以上，
        期间健康检查、登录、对话全部停摆。

两条都从外部可观察行为断言：状态码是 429、事件循环仍在跑。
"""

from __future__ import annotations

import asyncio
import time

import httpx

from app.core.tenant_context import TenantContext, bound
from tests.conftest import auth_headers, register_tenant


def _record_usage(tenant_id: str, user_id: str, *, prompt: int = 6, completion: int = 4) -> None:
    from app.core import db
    from app.services import usage as usage_service

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            usage_service.record(
                session,
                prompt_tokens=prompt,
                completion_tokens=completion,
                channel="stub",
                provider_model="ruopu-stub",
            )


def test_quota_rejection_is_429_not_200(client):
    """额度拒绝必须映射成 429，且这一轮不能留下 assistant 占位消息。"""

    owner = register_tenant(client, email="quota429@acme.test", tenant_name="Q429")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    limit = client.patch(
        "/api/billing/member-quotas",
        headers=headers,
        json={"user_id": user_id, "monthly_token_limit": 5, "note": "回归：额度拒绝契约"},
    )
    assert limit.status_code == 200, limit.text
    _record_usage(tenant_id, user_id, prompt=6, completion=4)  # 已用 10 > 5

    chat_id = client.post("/api/chat/sessions", headers=headers, json={"title": "额度拒绝"}).json()["id"]
    response = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "额度用尽时这一条应该被拒绝", "use_knowledge": False},
    )

    assert response.status_code == 429, response.text
    payload = response.json()["error"]
    assert payload["code"] == "quota_exceeded"
    assert "额度" in payload["message"]

    detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
    # 这一轮确实没有执行：用户消息 failed，且没有被补一条空的 assistant 回复
    assert [m["role"] for m in detail["messages"]] == ["user"]
    assert detail["messages"][0]["status"] == "failed"

    rows = client.get("/api/audit", headers=headers, params={"q": "quota_rejected"}).json()
    assert any(row["action"] == "chat.turn.quota_rejected" for row in rows), rows


def test_upload_does_not_block_the_event_loop(client, monkeypatch):
    """入库耗时 0.8 秒时，事件循环必须仍在按时 tick（DEF-07 的根因断言）。

    判据不是「上传成功」——修复前也成功——而是上传期间并发的协程是否被饿死。
    修复前 ingest 直接在事件循环里跑，ticks 会是 0 或 1；修复后按 50ms 计应 >= 8。
    """

    from app.services import knowledge as knowledge_service

    owner = register_tenant(client, email="uploop@acme.test", tenant_name="UPLOOP")
    headers = auth_headers(owner)

    original = knowledge_service.ingest_file

    def slow_ingest(*args, **kwargs):
        time.sleep(0.8)
        return original(*args, **kwargs)

    monkeypatch.setattr(knowledge_service, "ingest_file", slow_ingest)

    app = client.app

    async def scenario() -> tuple[int, int]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            upload = asyncio.create_task(
                async_client.post(
                    "/api/knowledge/documents",
                    headers=headers,
                    files={"file": ("slow.txt", "慢入库测试正文".encode("utf-8"), "text/plain")},
                    data={"title": "慢入库测试"},
                )
            )
            ticks = 0
            while not upload.done() and ticks < 40:
                await asyncio.sleep(0.05)
                ticks += 1
            response = await upload
            return response.status_code, ticks

    code, ticks = asyncio.run(scenario())
    assert code == 200
    assert ticks >= 8, f"上传期间事件循环只推进了 {ticks} 次 tick，说明入库仍占用事件循环"
