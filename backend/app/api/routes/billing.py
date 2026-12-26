"""计费与配额路由。"""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.tenant_context import require_role
from app.services import admin_dev, audit, cost as cost_service, quota

router = APIRouter()


class PriceIn(BaseModel):
    model: str
    input_price_per_1k: float = 0.0
    output_price_per_1k: float = 0.0
    currency: str = "CNY"


class MemberQuotaIn(BaseModel):
    user_id: str
    monthly_token_limit: int
    note: str = ""


@router.get("/billing/prices")
def list_prices(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return quota.list_prices(session)


@router.post("/billing/prices")
def set_price(
    payload: PriceIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = quota.set_price(
        session,
        model=payload.model,
        input_price_per_1k=payload.input_price_per_1k,
        output_price_per_1k=payload.output_price_per_1k,
        currency=payload.currency,
    )
    # 价格版本化：每次改价留一份目录快照，历史账单可回溯当时口径。
    # 快照失败不能影响改价本身，因此单独兜住异常并如实回报是否生成。
    version: int | None = None
    try:
        version = int(
            cost_service.snapshot_prices(session, note=f"改价：{payload.model}")["version"]
        )
    except Exception:  # noqa: BLE001 - 快照是附属产物，不应阻断改价
        version = None
    session.commit()
    return {
        "model": row.model,
        "input_price_per_1k": row.input_price_per_1k,
        "output_price_per_1k": row.output_price_per_1k,
        "currency": row.currency,
        "price_version": version,
    }


@router.get("/billing/member-quotas")
def list_member_quotas(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return quota.list_member_quotas(session)


@router.patch("/billing/member-quotas")
def set_member_quota(
    payload: MemberQuotaIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = quota.set_member_quota(session, payload.user_id, payload.monthly_token_limit, payload.note)
    session.commit()
    return {
        "user_id": row.user_id,
        "monthly_token_limit": row.monthly_token_limit,
        "used_tokens": quota.member_usage(session, row.user_id),
    }


@router.get("/billing/summary")
def billing_summary(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return quota.cost_summary(session)


@router.get("/audit/export.csv")
def export_audit_csv(
    q: str = Query(default=""),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> Response:
    # 批量导出是审计读的最高密度出口：一次最多 5000 行、含详情字段。
    # 与 /api/admin/data-export、/api/admin/retention 同级，要求 admin 及以上。
    require_role(session, "admin")
    rows = audit.list_entries(session, keyword=q, since=since, until=until, limit=5000)
    admin_dev.mark_audit_export(session, rows=len(rows))
    session.commit()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["时间", "操作者", "动作", "对象", "结果", "详情"])
    for row in rows:
        writer.writerow([row["created_at"], row["actor"], row["action"], row["target"], row["status"], row["detail"]])
    payload = "\ufeff" + buffer.getvalue()
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": 'attachment; filename="ruopu-audit.csv"'},
    )
