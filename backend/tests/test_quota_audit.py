"""配额与审计验收：成员额度拦截、成本折算、审计覆盖与 CSV 导出。"""

from __future__ import annotations

import pytest

from app.core.tenant_context import TenantContext, bound
from tests.conftest import auth_headers, register_tenant


def _record_usage(tenant_id: str, user_id: str, *, model: str = "ruopu-stub", prompt: int = 6, completion: int = 4):
    from app.core import db
    from app.services import usage as usage_service

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            usage_service.record(
                session,
                prompt_tokens=prompt,
                completion_tokens=completion,
                channel="stub",
                provider_model=model,
            )


def test_member_quota_blocks_before_upstream(client):
    owner = register_tenant(client, email="q1@acme.test", tenant_name="Q1")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    set_quota = client.patch(
        "/api/billing/member-quotas",
        headers=headers,
        json={"user_id": user_id, "monthly_token_limit": 5, "note": "演示额度"},
    )
    assert set_quota.status_code == 200, set_quota.text
    assert set_quota.json()["monthly_token_limit"] == 5

    _record_usage(tenant_id, user_id, prompt=6, completion=4)

    probe = client.post("/api/diagnostics/model/probe", headers=headers)
    assert probe.status_code == 429, probe.text
    assert "成员月度额度已用尽" in probe.text
    assert "10/5" in probe.text

    quotas = client.get("/api/billing/member-quotas", headers=headers).json()
    assert quotas[0]["used_tokens"] == 10


def test_tenant_budget_blocks_with_readable_reason(client):
    owner = register_tenant(client, email="q2@acme.test", tenant_name="Q2")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    client.patch("/api/admin/tenant", headers=headers, json={"monthly_token_limit": 5, "rpm_limit": 60})
    _record_usage(tenant_id, user_id, prompt=4, completion=4)

    probe = client.post("/api/diagnostics/model/probe", headers=headers)
    assert probe.status_code == 429, probe.text
    assert "本月 token 配额已用尽" in probe.text
    assert "8/5" in probe.text


def test_cost_summary_uses_model_price(client):
    owner = register_tenant(client, email="q3@acme.test", tenant_name="Q3")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    priced = client.post(
        "/api/billing/prices",
        headers=headers,
        json={"model": "ruopu-stub", "input_price_per_1k": 2.0, "output_price_per_1k": 4.0, "currency": "CNY"},
    )
    assert priced.status_code == 200, priced.text

    _record_usage(tenant_id, user_id, prompt=1000, completion=500)

    summary = client.get("/api/billing/summary", headers=headers).json()
    assert summary["currency"] == "CNY"
    entry = next(item for item in summary["by_model"] if item["model"] == "ruopu-stub")
    assert entry["priced"] is True
    assert entry["cost"] == pytest.approx(2.0 + 2.0, rel=1e-6)
    assert summary["total_cost"] == pytest.approx(4.0, rel=1e-6)


def test_cost_summary_uses_platform_reference_price_when_tenant_has_none(client, monkeypatch):
    from types import SimpleNamespace

    from app.services import quota

    owner = register_tenant(client, email="q3b@acme.test", tenant_name="Q3B")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]
    _record_usage(
        tenant_id,
        user_id,
        model="deepseek-v4-1-flash",
        prompt=1000,
        completion=500,
    )
    monkeypatch.setattr(
        quota,
        "get_settings",
        lambda: SimpleNamespace(
            llm_price_configured=True,
            llm_model="deepseek-v4-1-flash",
            llm_input_price_per_1k=0.002,
            llm_output_price_per_1k=0.008,
            llm_price_currency="CNY",
        ),
    )
    summary = client.get("/api/billing/summary", headers=headers).json()
    entry = next(item for item in summary["by_model"] if item["model"] == "deepseek-v4-1-flash")
    assert entry["priced"] is True
    assert entry["price_source"] == "platform_default"
    assert summary["total_cost"] == pytest.approx(0.006, rel=1e-6)
    listed = client.get("/api/billing/prices", headers=headers).json()
    assert listed[0]["model"] == "deepseek-v4-1-flash"
    assert listed[0]["source"] == "platform_default"


def test_audit_covers_expected_events_and_exports_csv(client):
    owner = register_tenant(client, email="q4@acme.test", tenant_name="Q4")
    headers = auth_headers(owner)

    client.post("/api/auth/login", json={"email": "q4@acme.test", "password": "Passw0rd!"})
    client.post("/api/admin/members", headers=headers, json={"email": "member@q4.test", "role": "member"})
    client.post("/api/knowledge/text", headers=headers, json={"title": "制度", "content": "差旅需提前申请。"})
    client.post(
        "/api/skills",
        headers=headers,
        json={"key": "sandbox.run", "name": "脚本", "kind": "tool", "risk_level": "high", "handler": "sandbox.run"},
    )
    invoked = client.post(
        "/api/skills/sandbox.run/invoke", headers=headers, json={"arguments": {"code": "1"}}
    ).json()
    client.post(
        f"/api/approvals/{invoked['approval_id']}/decision", headers=headers, json={"status": "approved"}
    )
    client.patch(
        "/api/billing/member-quotas",
        headers=headers,
        json={"user_id": owner["user"]["id"], "monthly_token_limit": 100},
    )
    client.patch("/api/admin/tenant", headers=headers, json={"name": "Q4 改名"})

    rows = client.get("/api/audit", headers=headers).json()
    actions = {row["action"] for row in rows}
    for expected in [
        "auth.login",
        "member.add",
        "knowledge.ingest",
        "tool.invoke",
        "approval.decide",
        "quota.member_set",
        "tenant.update",
    ]:
        assert expected in actions, f"缺少审计事件 {expected}；实际 {sorted(actions)}"

    export = client.get("/api/audit/export.csv", headers=headers)
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    body = export.text
    assert body.startswith("\ufeff") or body.startswith("时间")
    assert "auth.login" in body
    assert "member.add" in body

    filtered = client.get("/api/audit?q=kills", headers=headers)
    assert filtered.status_code == 200
