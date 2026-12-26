"""成本计量服务（FR-COST-001..007）。

边界：
- `usage_records` 只读：本模块不修改既有流水，更正以追加记录表达。
- 既有 `/billing/summary` 的返回语义不变；分摊、账单、预算、分析都在新端点上。
- 未登记单价的模型成本记 0 并标 `priced=false`，不猜价格。
- 预算告警是「当前用量 / 限额」的阈值判定，不外发通知。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.billing import ModelPrice
from app.models.cost import (
    Budget,
    CostAllocation,
    CostAnalysis,
    Invoice,
    InvoiceLine,
    PriceCatalogVersion,
    UsageCorrection,
    UsageMeter,
)
from app.models.usage import UsageRecord
from app.services import audit as audit_service
from app.services import quota as quota_service

DIMENSIONS = ("model", "member", "task")
METER_DIMENSIONS = ("total_tokens", "prompt_tokens", "completion_tokens", "calls")
BUDGET_SCOPES = ("tenant", "member", "model")


def _naive(value: datetime | None) -> datetime | None:
    """SQLite 存的是朴素时间，比较前统一去掉时区。"""

    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _month_range(now: datetime | None = None) -> tuple[datetime, datetime]:
    current = now or _now()
    start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end


def _price_map(session: Session, tenant_id: str) -> dict[str, ModelPrice]:
    # 与 /billing/summary 共用同一套口径：租户覆盖优先，平台默认参考价兜底。
    return quota_service.effective_price_map(session, tenant_id)  # type: ignore[return-value]


def _cost_of(price: ModelPrice | None, prompt: int, completion: int) -> float:
    if price is None:
        return 0.0
    return (prompt / 1000) * price.input_price_per_1k + (completion / 1000) * price.output_price_per_1k


# ---------------------------------------------------------------- FR-COST-001

def meter_row(row: UsageMeter) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "dimension": row.dimension,
        "unit": row.unit,
        "enabled": row.enabled,
        "note": row.note,
    }


def list_meters(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(UsageMeter).where(UsageMeter.tenant_id == context.tenant_id).order_by(UsageMeter.name)
    )
    return [meter_row(row) for row in rows]


def upsert_meter(
    session: Session, *, name: str, dimension: str = "total_tokens",
    unit: str = "tokens", enabled: bool = True, note: str = "",
) -> dict:
    require_role(session, "admin")
    context = require(session)
    key = str(name or "").strip()
    if not key or len(key) > 64:
        raise ValidationError("计量器名称必填且不超过 64 字符")
    if dimension not in METER_DIMENSIONS:
        raise ValidationError(f"计量维度只能是 {'、'.join(METER_DIMENSIONS)}")
    row = session.scalars(
        select(UsageMeter).where(
            UsageMeter.tenant_id == context.tenant_id, UsageMeter.name == key
        )
    ).first()
    if row is None:
        row = UsageMeter(
            id=new_id("mtr"), tenant_id=context.tenant_id, name=key,
            dimension=dimension, unit=unit[:24] or "tokens", enabled=enabled, note=note[:200],
        )
        session.add(row)
    else:
        row.dimension = dimension
        row.unit = unit[:24] or "tokens"
        row.enabled = enabled
        row.note = note[:200]
    audit_service.log(
        session, action="cost.meter.config", target=key,
        detail={"dimension": dimension, "unit": row.unit, "enabled": enabled},
    )
    session.flush()
    return meter_row(row)


# ---------------------------------------------------------------- FR-COST-002

def snapshot_prices(session: Session, *, note: str = "") -> dict:
    """把当前价格目录存成新版本；每次改价后调用一次。"""

    require_role(session, "admin")
    context = require(session)
    prices = [
        {
            "model": row.model,
            "input_price_per_1k": row.input_price_per_1k,
            "output_price_per_1k": row.output_price_per_1k,
            "currency": row.currency,
        }
        for row in _price_map(session, context.tenant_id).values()
    ]
    latest = session.scalars(
        select(PriceCatalogVersion)
        .where(PriceCatalogVersion.tenant_id == context.tenant_id)
        .order_by(PriceCatalogVersion.version.desc())
    ).first()
    version = (latest.version + 1) if latest else 1
    row = PriceCatalogVersion(
        id=new_id("pcv"),
        tenant_id=context.tenant_id,
        version=version,
        snapshot=json.dumps(prices, ensure_ascii=False),
        note=note[:200],
    )
    session.add(row)
    session.flush()
    return {"version": version, "models": len(prices), "note": row.note}


def list_price_versions(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(PriceCatalogVersion)
        .where(PriceCatalogVersion.tenant_id == context.tenant_id)
        .order_by(PriceCatalogVersion.version.desc())
    )
    return [
        {
            "version": row.version,
            "models": len(json.loads(row.snapshot or "[]")),
            "note": row.note,
            "status": row.status,
            "at": row.created_at.isoformat(),
        }
        for row in rows
    ]


# ---------------------------------------------------------------- FR-COST-003

def run_allocation(
    session: Session, *, dimension: str = "model",
    period_start: datetime | None = None, period_end: datetime | None = None,
) -> dict:
    require_role(session, "admin")
    context = require(session)
    if dimension not in DIMENSIONS:
        raise ValidationError(f"分摊维度只能是 {'、'.join(DIMENSIONS)}")
    start = _naive(period_start) or _month_range()[0]
    end = _naive(period_end) or _month_range()[1]
    if start >= end:
        raise ValidationError("开始时间必须早于结束时间")

    column = {
        "model": UsageRecord.provider_model,
        "member": UsageRecord.user_id,
        "task": UsageRecord.session_id,
    }[dimension]
    rows = session.execute(
        select(
            column,
            func.sum(UsageRecord.prompt_tokens),
            func.sum(UsageRecord.completion_tokens),
            func.sum(UsageRecord.total_tokens),
            func.count(),
        )
        .where(
            UsageRecord.tenant_id == context.tenant_id,
            UsageRecord.created_at >= start,
            UsageRecord.created_at < end,
        )
        .group_by(column)
    ).all()

    prices = _price_map(session, context.tenant_id)
    run_id = new_id("alc")
    total_cost = 0.0
    total_tokens = 0
    currency = "CNY"
    unpriced: list[str] = []
    lines: list[dict] = []
    for key, prompt, completion, total, calls in rows:
        name = str(key or "")
        price = prices.get(name) if dimension == "model" else None
        if dimension == "model":
            cost = _cost_of(price, int(prompt or 0), int(completion or 0))
            if price:
                currency = price.currency
            elif (total or 0) > 0:
                unpriced.append(name or "(unknown)")
        else:
            # 非模型维度：按该维度实际涉及的模型逐条计算后再汇总
            cost = 0.0
            detail = session.execute(
                select(
                    UsageRecord.provider_model,
                    func.sum(UsageRecord.prompt_tokens),
                    func.sum(UsageRecord.completion_tokens),
                )
                .where(
                    UsageRecord.tenant_id == context.tenant_id,
                    UsageRecord.created_at >= start,
                    UsageRecord.created_at < end,
                    column == key,
                )
                .group_by(UsageRecord.provider_model)
            ).all()
            for model, p_tokens, c_tokens in detail:
                model_price = prices.get(str(model or ""))
                cost += _cost_of(model_price, int(p_tokens or 0), int(c_tokens or 0))
                if model_price is None and int(p_tokens or 0) + int(c_tokens or 0) > 0:
                    unpriced.append(str(model or "(unknown)"))
        total_cost += cost
        total_tokens += int(total or 0)
        row = CostAllocation(
            id=new_id("cal"),
            tenant_id=context.tenant_id,
            run_id=run_id,
            dimension=dimension,
            key=name,
            prompt_tokens=int(prompt or 0),
            completion_tokens=int(completion or 0),
            total_tokens=int(total or 0),
            calls=int(calls or 0),
            cost=round(cost, 6),
            currency=currency,
            priced=not (price is None and dimension == "model"),
            period_start=start,
            period_end=end,
        )
        session.add(row)
        lines.append(
            {
                "key": name,
                "total_tokens": int(total or 0),
                "calls": int(calls or 0),
                "cost": round(cost, 4),
            }
        )
    audit_service.log(
        session, action="cost.allocation.run", target=dimension,
        detail={"run_id": run_id, "rows": len(lines), "total_cost": round(total_cost, 4)},
    )
    session.flush()
    return {
        "run_id": run_id,
        "dimension": dimension,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "total_cost": round(total_cost, 4),
        "total_tokens": total_tokens,
        "currency": currency,
        "unpriced": sorted(set(unpriced)),
        "lines": lines,
    }


def list_allocations(session: Session, *, run_id: str = "", limit: int = 200) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(CostAllocation).where(CostAllocation.tenant_id == context.tenant_id)
    if run_id:
        stmt = stmt.where(CostAllocation.run_id == run_id)
    rows = session.scalars(stmt.order_by(CostAllocation.created_at.desc()).limit(limit))
    return [
        {
            "run_id": row.run_id,
            "dimension": row.dimension,
            "key": row.key,
            "total_tokens": row.total_tokens,
            "calls": row.calls,
            "cost": round(row.cost, 4),
            "currency": row.currency,
            "priced": row.priced,
            "at": row.created_at.isoformat(),
        }
        for row in rows
    ]


# ---------------------------------------------------------------- FR-COST-004

def issue_invoice(
    session: Session, *, period_start: datetime, period_end: datetime, note: str = ""
) -> dict:
    require_role(session, "admin")
    context = require(session)
    start = _naive(period_start)
    end = _naive(period_end)
    if not start or not end or start >= end:
        raise ValidationError("账单周期无效")

    allocation = run_allocation(
        session, dimension="model", period_start=start, period_end=end
    )
    count = session.scalar(
        select(func.count()).select_from(Invoice).where(Invoice.tenant_id == context.tenant_id)
    ) or 0
    number = f"INV-{start.strftime('%Y%m')}-{int(count) + 1:04d}"
    invoice = Invoice(
        id=new_id("inv"),
        tenant_id=context.tenant_id,
        number=number,
        period_start=start,
        period_end=end,
        total=allocation["total_cost"],
        currency=allocation["currency"],
        status="issued",
        issued_at=_now(),
        note=note[:200],
    )
    session.add(invoice)
    for line in allocation["lines"]:
        session.add(
            InvoiceLine(
                id=new_id("ivl"),
                tenant_id=context.tenant_id,
                invoice_id=invoice.id,
                label=line["key"] or "(unknown)",
                dimension="model",
                quantity=line["total_tokens"],
                amount=line["cost"],
                currency=allocation["currency"],
            )
        )
    audit_service.log(
        session, action="cost.invoice.issue", target=number,
        detail={"total": invoice.total, "lines": len(allocation["lines"])},
    )
    session.flush()
    return invoice_row(session, invoice)


def invoice_row(session: Session, row: Invoice) -> dict:
    lines = session.scalars(
        select(InvoiceLine).where(
            InvoiceLine.tenant_id == row.tenant_id, InvoiceLine.invoice_id == row.id
        )
    )
    return {
        "id": row.id,
        "number": row.number,
        "period_start": row.period_start.isoformat(),
        "period_end": row.period_end.isoformat(),
        "total": round(row.total, 4),
        "currency": row.currency,
        "status": row.status,
        "issued_at": row.issued_at.isoformat() if row.issued_at else None,
        "note": row.note,
        "lines": [
            {
                "label": line.label,
                "dimension": line.dimension,
                "quantity": line.quantity,
                "amount": round(line.amount, 4),
            }
            for line in lines
        ],
    }


def list_invoices(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Invoice)
        .where(Invoice.tenant_id == context.tenant_id)
        .order_by(Invoice.created_at.desc())
    )
    return [invoice_row(session, row) for row in rows]


def export_invoice_csv(session: Session, invoice_id: str) -> str:
    require_role(session, "member")
    context = require(session)
    row = session.get(Invoice, invoice_id)
    if row is None or row.tenant_id != context.tenant_id:
        raise NotFound("账单不存在")
    data = invoice_row(session, row)
    lines = ["label,dimension,quantity,amount,currency"]
    for line in data["lines"]:
        lines.append(
            f'"{line["label"]}",{line["dimension"]},{line["quantity"]},{line["amount"]},{data["currency"]}'
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- FR-COST-005

def budget_row(session: Session, row: Budget) -> dict:
    context = require(session)
    start, end = _month_range()
    prices = _price_map(session, context.tenant_id)
    stmt = select(
        UsageRecord.provider_model,
        UsageRecord.user_id,
        func.sum(UsageRecord.prompt_tokens),
        func.sum(UsageRecord.completion_tokens),
    ).where(
        UsageRecord.tenant_id == context.tenant_id,
        UsageRecord.created_at >= start,
        UsageRecord.created_at < end,
    )
    if row.scope == "member":
        stmt = stmt.where(UsageRecord.user_id == row.key)
    elif row.scope == "model":
        stmt = stmt.where(UsageRecord.provider_model == row.key)
    stmt = stmt.group_by(UsageRecord.provider_model, UsageRecord.user_id)

    used_cost = 0.0
    for model, _user, prompt, completion in session.execute(stmt).all():
        used_cost += _cost_of(prices.get(str(model or "")), int(prompt or 0), int(completion or 0))
    ratio = (used_cost / row.limit_amount * 100) if row.limit_amount > 0 else 0.0
    return {
        "id": row.id,
        "scope": row.scope,
        "key": row.key,
        "period": row.period,
        "limit_amount": round(row.limit_amount, 4),
        "currency": row.currency,
        "threshold": row.threshold,
        "enabled": row.enabled,
        "used": round(used_cost, 4),
        "ratio": round(ratio, 2),
        "alert": bool(row.enabled and row.limit_amount > 0 and ratio >= row.threshold),
        "exceeded": bool(row.enabled and row.limit_amount > 0 and used_cost > row.limit_amount),
    }


def upsert_budget(
    session: Session, *, scope: str = "tenant", key: str = "", limit_amount: float,
    currency: str = "CNY", threshold: int = 80, period: str = "monthly", enabled: bool = True,
) -> dict:
    require_role(session, "admin")
    context = require(session)
    if scope not in BUDGET_SCOPES:
        raise ValidationError(f"预算范围只能是 {'、'.join(BUDGET_SCOPES)}")
    if period != "monthly":
        raise ValidationError("当前仅支持月度预算")
    if limit_amount <= 0:
        raise ValidationError("预算上限必须大于 0")
    if not 1 <= int(threshold) <= 100:
        raise ValidationError("告警阈值必须在 1–100 之间")
    if scope != "tenant" and not str(key or "").strip():
        raise ValidationError("成员或模型预算必须指定对象")
    row = session.scalars(
        select(Budget).where(
            Budget.tenant_id == context.tenant_id, Budget.scope == scope,
            Budget.key == (str(key or "").strip()),
        )
    ).first()
    if row is None:
        row = Budget(
            id=new_id("bdg"), tenant_id=context.tenant_id, scope=scope,
            key=str(key or "").strip(), period=period,
            limit_amount=float(limit_amount), currency=currency[:8] or "CNY",
            threshold=int(threshold), enabled=enabled,
        )
        session.add(row)
    else:
        row.limit_amount = float(limit_amount)
        row.currency = currency[:8] or "CNY"
        row.threshold = int(threshold)
        row.enabled = enabled
    audit_service.log(
        session, action="budget.update", target=f"{scope}:{row.key}",
        detail={"limit": row.limit_amount, "threshold": row.threshold},
    )
    session.flush()
    return budget_row(session, row)


def list_budgets(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Budget).where(Budget.tenant_id == context.tenant_id).order_by(Budget.scope, Budget.key)
    )
    return [budget_row(session, row) for row in rows]


# ---------------------------------------------------------------- FR-COST-006

def analyze(session: Session, *, window_days: int = 30, note: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    if not 1 <= int(window_days) <= 365:
        raise ValidationError("分析窗口需在 1–365 天之间")
    end = _now()
    start = end - timedelta(days=int(window_days))
    prices = _price_map(session, context.tenant_id)

    detail = session.execute(
        select(
            UsageRecord.provider_model,
            UsageRecord.user_id,
            func.sum(UsageRecord.prompt_tokens),
            func.sum(UsageRecord.completion_tokens),
            func.sum(UsageRecord.total_tokens),
            func.count(),
        )
        .where(
            UsageRecord.tenant_id == context.tenant_id,
            UsageRecord.created_at >= start,
            UsageRecord.created_at < end,
        )
        .group_by(UsageRecord.provider_model, UsageRecord.user_id)
    ).all()

    by_model: dict[str, dict] = {}
    by_member: dict[str, dict] = {}
    total_cost = 0.0
    total_tokens = 0
    for model, user, prompt, completion, total, calls in detail:
        cost = _cost_of(prices.get(str(model or "")), int(prompt or 0), int(completion or 0))
        total_cost += cost
        total_tokens += int(total or 0)
        model_key = str(model or "(unknown)")
        member_key = str(user or "(unknown)")
        for bucket, key in ((by_model, model_key), (by_member, member_key)):
            item = bucket.setdefault(key, {"tokens": 0, "calls": 0, "cost": 0.0})
            item["tokens"] += int(total or 0)
            item["calls"] += int(calls or 0)
            item["cost"] += cost

    def shape(bucket: dict[str, dict]) -> list[dict]:
        rows = [
            {
                "key": key,
                "tokens": value["tokens"],
                "calls": value["calls"],
                "cost": round(value["cost"], 4),
                "share": round(value["cost"] / total_cost * 100, 2) if total_cost > 0 else 0.0,
            }
            for key, value in bucket.items()
        ]
        return sorted(rows, key=lambda item: item["cost"], reverse=True)

    payload = {
        "window_days": int(window_days),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "total_cost": round(total_cost, 4),
        "total_tokens": total_tokens,
        "by_model": shape(by_model),
        "by_member": shape(by_member),
        "unpriced_models": sorted(
            {str(model or "(unknown)") for model, *_ in detail if str(model or "") not in prices}
        ),
        "budgets": [budget_row(session, row) for row in session.scalars(
            select(Budget).where(Budget.tenant_id == context.tenant_id, Budget.enabled.is_(True))
        )],
    }
    row = CostAnalysis(
        id=new_id("can"), tenant_id=context.tenant_id, window_days=int(window_days),
        payload=json.dumps(payload, ensure_ascii=False), note=note[:200],
    )
    session.add(row)
    audit_service.log(
        session, action="cost.analysis.view", target=str(window_days),
        detail={"total_cost": payload["total_cost"], "models": len(payload["by_model"])},
    )
    session.flush()
    return {**payload, "id": row.id, "at": row.created_at.isoformat()}


def list_analyses(session: Session, *, limit: int = 20) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(CostAnalysis).where(CostAnalysis.tenant_id == context.tenant_id)
        .order_by(CostAnalysis.created_at.desc()).limit(limit)
    )
    return [
        {
            "id": row.id,
            "window_days": row.window_days,
            "payload": json.loads(row.payload or "{}"),
            "note": row.note,
            "at": row.created_at.isoformat(),
        }
        for row in rows
    ]


# ---------------------------------------------------------------- FR-COST-007

def add_correction(
    session: Session, *, usage_id: str, delta_tokens: int = 0, delta_cost: float = 0.0,
    reason: str = "",
) -> dict:
    require_role(session, "admin")
    context = require(session)
    usage = session.get(UsageRecord, str(usage_id or "").strip())
    if usage is None or usage.tenant_id != context.tenant_id:
        raise NotFound("计量流水不存在")
    if int(delta_tokens) == 0 and float(delta_cost) == 0:
        raise ValidationError("更正差额不能同时为 0")
    if not str(reason or "").strip():
        raise ValidationError("更正必须写明原因")
    row = UsageCorrection(
        id=new_id("ucr"),
        tenant_id=context.tenant_id,
        usage_id=usage.id,
        delta_tokens=int(delta_tokens),
        delta_cost=round(float(delta_cost), 6),
        reason=str(reason)[:200],
        actor=context.user_id or "",
    )
    session.add(row)
    audit_service.log(
        session, action="cost.correction", target=usage.id,
        detail={"delta_tokens": int(delta_tokens), "delta_cost": float(delta_cost), "reason": row.reason},
    )
    session.flush()
    return {
        "id": row.id,
        "usage_id": row.usage_id,
        "delta_tokens": row.delta_tokens,
        "delta_cost": row.delta_cost,
        "reason": row.reason,
        "status": row.status,
        "at": row.created_at.isoformat(),
    }


def list_corrections(session: Session, *, limit: int = 200) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(UsageCorrection).where(UsageCorrection.tenant_id == context.tenant_id)
        .order_by(UsageCorrection.created_at.desc()).limit(limit)
    )
    return [
        {
            "id": row.id,
            "usage_id": row.usage_id,
            "delta_tokens": row.delta_tokens,
            "delta_cost": round(row.delta_cost, 4),
            "reason": row.reason,
            "actor": row.actor,
            "status": row.status,
            "at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def reconcile(session: Session) -> dict:
    """对账：原始计量 vs 分摊合计 + 更正，输出差异而不是静默抹平。"""

    require_role(session, "member")
    context = require(session)
    usage_total = session.scalar(
        select(func.sum(UsageRecord.total_tokens)).where(UsageRecord.tenant_id == context.tenant_id)
    ) or 0
    allocation_total = session.scalar(
        select(func.sum(CostAllocation.total_tokens)).where(
            CostAllocation.tenant_id == context.tenant_id, CostAllocation.dimension == "model"
        )
    ) or 0
    correction_total = session.scalar(
        select(func.sum(UsageCorrection.delta_tokens)).where(
            UsageCorrection.tenant_id == context.tenant_id, UsageCorrection.status == "applied"
        )
    ) or 0
    expected = int(allocation_total) + int(correction_total)
    return {
        "usage_tokens": int(usage_total),
        "allocation_tokens": int(allocation_total),
        "correction_tokens": int(correction_total),
        "expected_tokens": expected,
        "difference": int(usage_total) - expected,
        "balanced": int(usage_total) == expected,
        "note": "分摊未运行时 allocation_tokens 为 0，差异属正常；对账口径为模型维度分摊。",
    }
