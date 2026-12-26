"""成本计量能力域路由（FR-COST-001..007）。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import cost as cost_service

router = APIRouter()


class MeterIn(BaseModel):
    name: str
    dimension: str = "total_tokens"
    unit: str = "tokens"
    enabled: bool = True
    note: str = ""


class AllocationIn(BaseModel):
    dimension: str = "model"
    period_start: datetime | None = None
    period_end: datetime | None = None


class InvoiceIn(BaseModel):
    period_start: datetime
    period_end: datetime
    note: str = ""


class BudgetIn(BaseModel):
    scope: str = "tenant"
    key: str = ""
    limit_amount: float
    currency: str = "CNY"
    threshold: int = 80
    period: str = "monthly"
    enabled: bool = True


class AnalysisIn(BaseModel):
    window_days: int = 30
    note: str = ""


class CorrectionIn(BaseModel):
    usage_id: str
    delta_tokens: int = 0
    delta_cost: float = 0.0
    reason: str


@router.get("/billing/meters")
def list_meters(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_meters(session)


@router.post("/billing/meters", status_code=201)
def upsert_meter(
    payload: MeterIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.upsert_meter(
        session,
        name=payload.name,
        dimension=payload.dimension,
        unit=payload.unit,
        enabled=payload.enabled,
        note=payload.note,
    )
    session.commit()
    return result


@router.get("/billing/price-versions")
def list_price_versions(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_price_versions(session)


@router.post("/billing/price-versions", status_code=201)
def snapshot_price_versions(
    payload: dict | None = None,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.snapshot_prices(session, note=str((payload or {}).get("note") or ""))
    session.commit()
    return result


@router.get("/billing/allocations")
def list_allocations(
    run_id: str = Query(default=""),
    limit: int = Query(default=200, ge=1, le=500),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_allocations(session, run_id=run_id, limit=limit)


@router.post("/billing/allocations", status_code=201)
def run_allocation(
    payload: AllocationIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.run_allocation(
        session,
        dimension=payload.dimension,
        period_start=payload.period_start,
        period_end=payload.period_end,
    )
    session.commit()
    return result


@router.get("/billing/invoices")
def list_invoices(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_invoices(session)


@router.post("/billing/invoices", status_code=201)
def issue_invoice(
    payload: InvoiceIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.issue_invoice(
        session,
        period_start=payload.period_start,
        period_end=payload.period_end,
        note=payload.note,
    )
    session.commit()
    return result


@router.get("/billing/invoices/{invoice_id}/export.csv", response_class=PlainTextResponse)
def export_invoice(
    invoice_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> PlainTextResponse:
    text = cost_service.export_invoice_csv(session, invoice_id)
    return PlainTextResponse(
        "\ufeff" + text,
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": f'attachment; filename="{invoice_id}.csv"'},
    )


@router.get("/billing/budgets")
def list_budgets(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_budgets(session)


@router.post("/billing/budgets", status_code=201)
def upsert_budget(
    payload: BudgetIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.upsert_budget(
        session,
        scope=payload.scope,
        key=payload.key,
        limit_amount=payload.limit_amount,
        currency=payload.currency,
        threshold=payload.threshold,
        period=payload.period,
        enabled=payload.enabled,
    )
    session.commit()
    return result


@router.get("/billing/analysis")
def list_analyses(
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_analyses(session, limit=limit)


@router.post("/billing/analysis", status_code=201)
def build_analysis(
    payload: AnalysisIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.analyze(session, window_days=payload.window_days, note=payload.note)
    session.commit()
    return result


@router.get("/billing/corrections")
def list_corrections(
    limit: int = Query(default=200, ge=1, le=500),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return cost_service.list_corrections(session, limit=limit)


@router.get("/billing/corrections/reconcile")
def reconcile(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return cost_service.reconcile(session)


@router.post("/billing/corrections", status_code=201)
def add_correction(
    payload: CorrectionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = cost_service.add_correction(
        session,
        usage_id=payload.usage_id,
        delta_tokens=payload.delta_tokens,
        delta_cost=payload.delta_cost,
        reason=payload.reason,
    )
    session.commit()
    return result
