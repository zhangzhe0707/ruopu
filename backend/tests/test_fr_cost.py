"""FR-COST-001..007 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="COST 租户")
    return owner, auth_headers(owner)


def _usage(
    owner: dict,
    *,
    model: str = "price-mock",
    prompt: int = 1000,
    completion: int = 500,
    session_id: str = "chs_cost",
    minutes_ago: int = 1,
) -> str:
    """直接落一条计量流水：成本域的输入是流水，不是接口。"""

    from app.core import db
    from app.core.security import new_id
    from app.core.tenant_context import TenantContext, bound
    from app.models.usage import UsageRecord

    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]
    record_id = new_id("usg")
    created = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            session.add(
                UsageRecord(
                    id=record_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    agent_key="default",
                    session_id=session_id,
                    channel="gateway",
                    provider_model=model,
                    prompt_tokens=prompt,
                    completion_tokens=completion,
                    total_tokens=prompt + completion,
                    latency_ms=12,
                    status="ok",
                    created_at=created,
                    updated_at=created,
                )
            )
            session.commit()
    return record_id


def _price(client, headers, model: str = "price-mock") -> None:
    response = client.post(
        "/api/billing/prices",
        headers=headers,
        json={"model": model, "input_price_per_1k": 1.0, "output_price_per_1k": 2.0},
    )
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------- COST-001

def test_fr_cost_001_normal(client):
    _owner, headers = _tenant(client, "cost001@acme.test")
    created = client.post(
        "/api/billing/meters",
        headers=headers,
        json={"name": "tokens", "dimension": "total_tokens", "unit": "tokens", "note": "主计量"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["dimension"] == "total_tokens"
    rows = client.get("/api/billing/meters", headers=headers).json()
    assert [row["name"] for row in rows] == ["tokens"]
    # 同一名称再提交视为更新而不是新增
    updated = client.post(
        "/api/billing/meters",
        headers=headers,
        json={"name": "tokens", "dimension": "calls", "unit": "calls", "enabled": False},
    )
    assert updated.status_code == 201
    assert updated.json()["dimension"] == "calls"
    assert len(client.get("/api/billing/meters", headers=headers).json()) == 1


def test_fr_cost_001_invalid(client):
    _owner, headers = _tenant(client, "cost001bad@acme.test")
    bad = client.post(
        "/api/billing/meters",
        headers=headers,
        json={"name": "x", "dimension": "wall_clock"},
    )
    assert bad.status_code == 422
    empty = client.post("/api/billing/meters", headers=headers, json={"name": "  "})
    assert empty.status_code == 422


# ---------------------------------------------------------------- COST-002

def test_fr_cost_002_normal(client):
    _owner, headers = _tenant(client, "cost002@acme.test")
    _price(client, headers)
    body = client.post(
        "/api/billing/prices",
        headers=headers,
        json={"model": "price-mock", "input_price_per_1k": 1.5, "output_price_per_1k": 3.0},
    ).json()
    assert body["price_version"] == 2, body
    versions = client.get("/api/billing/price-versions", headers=headers).json()
    assert [row["version"] for row in versions] == [2, 1]
    assert versions[0]["models"] == 1
    # 既有 /billing/prices 的字段语义不变
    prices = client.get("/api/billing/prices", headers=headers).json()
    assert prices[0]["input_price_per_1k"] == 1.5


def test_fr_cost_002_invalid(client):
    _owner, headers = _tenant(client, "cost002bad@acme.test")
    negative = client.post(
        "/api/billing/prices",
        headers=headers,
        json={"model": "price-mock", "input_price_per_1k": -1, "output_price_per_1k": 1},
    )
    assert negative.status_code == 422
    blank = client.post(
        "/api/billing/prices",
        headers=headers,
        json={"model": "  ", "input_price_per_1k": 1, "output_price_per_1k": 1},
    )
    assert blank.status_code == 422


# ---------------------------------------------------------------- COST-003

def test_fr_cost_003_normal(client):
    owner, headers = _tenant(client, "cost003@acme.test")
    _price(client, headers)
    _usage(owner, prompt=1000, completion=500)
    _usage(owner, prompt=2000, completion=0, session_id="chs_other")
    result = client.post(
        "/api/billing/allocations", headers=headers, json={"dimension": "model"}
    )
    assert result.status_code == 201, result.text
    body = result.json()
    assert body["dimension"] == "model"
    assert body["total_tokens"] == 3500
    # 1000/1000*1 + 500/1000*2 = 2.0；2000/1000*1 = 2.0
    assert body["total_cost"] == 4.0
    assert body["unpriced"] == []
    rows = client.get(f"/api/billing/allocations?run_id={body['run_id']}", headers=headers).json()
    assert len(rows) == 1

    member = client.post(
        "/api/billing/allocations", headers=headers, json={"dimension": "member"}
    ).json()
    assert member["total_cost"] == 4.0
    task = client.post(
        "/api/billing/allocations", headers=headers, json={"dimension": "task"}
    ).json()
    assert len(task["lines"]) == 2


def test_fr_cost_003_invalid(client):
    _owner, headers = _tenant(client, "cost003bad@acme.test")
    bad_dimension = client.post(
        "/api/billing/allocations", headers=headers, json={"dimension": "planet"}
    )
    assert bad_dimension.status_code == 422
    now = datetime.now(timezone.utc)
    bad_range = client.post(
        "/api/billing/allocations",
        headers=headers,
        json={
            "dimension": "model",
            "period_start": now.isoformat(),
            "period_end": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert bad_range.status_code == 422


# ---------------------------------------------------------------- COST-004

def test_fr_cost_004_normal(client):
    owner, headers = _tenant(client, "cost004@acme.test")
    _price(client, headers)
    _usage(owner)
    start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=32)
    end = end.replace(day=1)
    issued = client.post(
        "/api/billing/invoices",
        headers=headers,
        json={"period_start": start.isoformat(), "period_end": end.isoformat(), "note": "首期"},
    )
    assert issued.status_code == 201, issued.text
    body = issued.json()
    assert body["number"].startswith("INV-")
    assert body["total"] == 2.0
    assert body["lines"][0]["quantity"] == 1500
    invoices = client.get("/api/billing/invoices", headers=headers).json()
    assert len(invoices) == 1
    csv_text = client.get(
        f"/api/billing/invoices/{body['id']}/export.csv", headers=headers
    ).text
    assert "label,dimension,quantity,amount" in csv_text
    assert "price-mock" in csv_text


def test_fr_cost_004_invalid(client):
    _owner, headers = _tenant(client, "cost004bad@acme.test")
    now = datetime.now(timezone.utc)
    bad = client.post(
        "/api/billing/invoices",
        headers=headers,
        json={"period_start": now.isoformat(), "period_end": now.isoformat()},
    )
    assert bad.status_code == 422


# ---------------------------------------------------------------- COST-005

def test_fr_cost_005_normal(client):
    owner, headers = _tenant(client, "cost005@acme.test")
    _price(client, headers)
    _usage(owner)
    created = client.post(
        "/api/billing/budgets",
        headers=headers,
        json={"scope": "tenant", "limit_amount": 1.0, "threshold": 80},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["used"] == 2.0
    assert body["ratio"] == 200.0
    assert body["alert"] is True and body["exceeded"] is True
    rows = client.get("/api/billing/budgets", headers=headers).json()
    assert len(rows) == 1


def test_fr_cost_005_invalid(client):
    _owner, headers = _tenant(client, "cost005bad@acme.test")
    zero = client.post(
        "/api/billing/budgets", headers=headers, json={"scope": "tenant", "limit_amount": 0}
    )
    assert zero.status_code == 422
    bad_scope = client.post(
        "/api/billing/budgets",
        headers=headers,
        json={"scope": "galaxy", "limit_amount": 10},
    )
    assert bad_scope.status_code == 422
    no_key = client.post(
        "/api/billing/budgets",
        headers=headers,
        json={"scope": "member", "limit_amount": 10},
    )
    assert no_key.status_code == 422


# ---------------------------------------------------------------- COST-006

def test_fr_cost_006_normal(client):
    owner, headers = _tenant(client, "cost006@acme.test")
    _price(client, headers)
    _usage(owner, prompt=1000, completion=1000)
    _usage(owner, prompt=500, completion=0, session_id="chs_second")
    result = client.post(
        "/api/billing/analysis", headers=headers, json={"window_days": 30, "note": "例行"}
    )
    assert result.status_code == 201, result.text
    body = result.json()
    assert body["window_days"] == 30
    assert body["total_tokens"] == 2500
    # 1000/1000*1 + 1000/1000*2 = 3.0；500/1000*1 = 0.5
    assert body["total_cost"] == 3.5
    assert body["by_model"][0]["key"] == "price-mock"
    assert body["by_model"][0]["share"] == 100.0
    assert len(body["by_member"]) == 1
    history = client.get("/api/billing/analysis?limit=5", headers=headers).json()
    assert len(history) == 1
    assert history[0]["payload"]["total_cost"] == 3.5


def test_fr_cost_006_invalid(client):
    _owner, headers = _tenant(client, "cost006bad@acme.test")
    zero = client.post("/api/billing/analysis", headers=headers, json={"window_days": 0})
    assert zero.status_code == 422
    too_long = client.post("/api/billing/analysis", headers=headers, json={"window_days": 999})
    assert too_long.status_code == 422


# ---------------------------------------------------------------- COST-007

def test_fr_cost_007_normal(client):
    owner, headers = _tenant(client, "cost007@acme.test")
    _price(client, headers)
    usage_id = _usage(owner)
    client.post("/api/billing/allocations", headers=headers, json={"dimension": "model"})

    before = client.get("/api/billing/corrections/reconcile", headers=headers).json()
    assert before["balanced"] is True
    assert before["usage_tokens"] == 1500

    corrected = client.post(
        "/api/billing/corrections",
        headers=headers,
        json={"usage_id": usage_id, "delta_tokens": 100, "reason": "上游重试导致重复计量"},
    )
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()["delta_tokens"] == 100

    after = client.get("/api/billing/corrections/reconcile", headers=headers).json()
    assert after["correction_tokens"] == 100
    assert after["difference"] == -100
    assert after["balanced"] is False
    rows = client.get("/api/billing/corrections", headers=headers).json()
    assert len(rows) == 1 and rows[0]["reason"]
    # 原始流水未被改写
    assert client.get("/api/billing/corrections/reconcile", headers=headers).json()["usage_tokens"] == 1500


def test_fr_cost_007_invalid(client):
    _owner, headers = _tenant(client, "cost007bad@acme.test")
    missing = client.post(
        "/api/billing/corrections",
        headers=headers,
        json={"usage_id": "usg_missing", "delta_tokens": 10, "reason": "笔误"},
    )
    assert missing.status_code == 404
    owner, headers2 = _tenant(client, "cost007bad2@acme.test")
    usage_id = _usage(owner)
    no_reason = client.post(
        "/api/billing/corrections",
        headers=headers2,
        json={"usage_id": usage_id, "delta_tokens": 10},
    )
    assert no_reason.status_code == 422
    zero_delta = client.post(
        "/api/billing/corrections",
        headers=headers2,
        json={"usage_id": usage_id, "delta_tokens": 0, "delta_cost": 0, "reason": "无变化"},
    )
    assert zero_delta.status_code == 422
