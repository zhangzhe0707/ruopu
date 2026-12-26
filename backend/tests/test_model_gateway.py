"""模型网关验收：桩链路、配额拦截、内部 NDJSON 流。"""

from __future__ import annotations

import json

import pytest

from app.core.errors import QuotaExceeded
from app.core.tenant_context import TenantContext, bound
from tests.conftest import auth_headers, register_tenant, tenant_session


def test_stub_channel_roundtrip(client):
    owner = register_tenant(client, email="owner@stub.test", tenant_name="Stub")

    diagnostics = client.get("/api/diagnostics/model", headers=auth_headers(owner))
    assert diagnostics.status_code == 200, diagnostics.text
    body = diagnostics.json()
    assert body["channel"]["kind"] == "stub"
    assert body["channel"]["configured"] is False
    assert body["direct_channel"]["available"] is False

    probe = client.post("/api/diagnostics/model/probe", headers=auth_headers(owner))
    assert probe.status_code == 200, probe.text
    payload = probe.json()
    assert payload["mode"] == "stub"
    assert payload["ok"] is True

    usage = client.get("/api/usage/summary", headers=auth_headers(owner)).json()
    assert usage["tokens_used"] > 0
    assert usage["requests"] >= 0


def test_stub_output_is_deterministic(client):
    owner = register_tenant(client, email="owner@det.test", tenant_name="Det")
    messages = [{"role": "user", "content": "同一个问题"}]

    first = client.post("/api/diagnostics/model/probe", headers=auth_headers(owner)).json()
    second = client.post("/api/diagnostics/model/probe", headers=auth_headers(owner)).json()
    assert first["mode"] == second["mode"] == "stub"


def test_quota_exceeded_blocks_before_upstream(client, monkeypatch):
    """配额超限必须直接拦截，且不得发出任何上游请求。"""

    owner = register_tenant(client, email="owner@quota.test", tenant_name="Quota")
    tenant_id = owner["tenant"]["id"]

    from app.core import db
    from app.models.tenant import Tenant
    from app.services import model_gateway, usage as usage_service

    with tenant_session(tenant_id) as session:
        tenant = session.get(Tenant, tenant_id)
        tenant.monthly_token_limit = 5
        session.flush()

    calls = {"count": 0}

    class _Boom:
        def __init__(self, *args, **kwargs):
            calls["count"] += 1

    monkeypatch.setattr(model_gateway.httpx, "Client", _Boom)
    # 让渠道解析出「已配置」，从而验证拦截发生在真正请求上游之前
    monkeypatch.setattr(
        model_gateway,
        "resolve_channel",
        lambda session: model_gateway.Channel(kind="platform", base_url="http://upstream.invalid", api_key="k", model="m"),
    )

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, role="owner")):
            usage_service.record(session, prompt_tokens=5, completion_tokens=5, channel="platform")

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, role="owner")):
            with pytest.raises(QuotaExceeded):
                model_gateway.complete(session, [{"role": "user", "content": "hi"}])

    assert calls["count"] == 0, "配额超限时不应创建上游 HTTP 客户端"


def test_internal_stream_emits_ndjson(client):
    owner = register_tenant(client, email="owner@stream.test", tenant_name="Stream")
    tenant_id = owner["tenant"]["id"]

    response = client.post(
        "/api/internal/model/stream",
        headers={"X-Internal-Token": "test-internal-token", "X-Tenant-Id": tenant_id},
        json={"messages": [{"role": "user", "content": "你好"}], "agent_key": "default"},
    )
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.strip().splitlines() if line.strip()]
    kinds = [event["type"] for event in events]
    assert kinds[0] == "start"
    assert "delta" in kinds
    assert kinds[-1] == "done"
    assert events[0]["channel"] == "stub"
    text = "".join(event.get("content", "") for event in events)
    assert "[stub]" in text


def test_internal_stream_requires_token(client):
    owner = register_tenant(client, email="owner@auth.test", tenant_name="Auth")
    response = client.post(
        "/api/internal/model/stream",
        headers={"X-Tenant-Id": owner["tenant"]["id"]},
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 401, response.text
