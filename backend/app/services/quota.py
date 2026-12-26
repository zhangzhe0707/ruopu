"""配额与成本：成员额度、模型单价、用量折算。"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.billing import MemberQuota, ModelPrice
from app.models.usage import UsageRecord
from app.services import audit


def member_limit(session: Session, user_id: str) -> int:
    context = require(session)
    row = session.scalars(
        select(MemberQuota).where(
            MemberQuota.tenant_id == context.tenant_id, MemberQuota.user_id == str(user_id)
        )
    ).first()
    return int(row.monthly_token_limit) if row else 0


def member_usage(session: Session, user_id: str) -> int:
    context = require(session)
    total = session.scalar(
        select(func.coalesce(func.sum(UsageRecord.total_tokens), 0)).where(
            UsageRecord.tenant_id == context.tenant_id,
            UsageRecord.user_id == str(user_id),
        )
    )
    return int(total or 0)


def set_member_quota(session: Session, user_id: str, limit: int, note: str = "") -> MemberQuota:
    require_role(session, "admin")
    context = require(session)
    if int(limit) < 0:
        raise ValidationError("额度不能为负；0 表示沿用租户额度")
    row = session.scalars(
        select(MemberQuota).where(
            MemberQuota.tenant_id == context.tenant_id, MemberQuota.user_id == str(user_id)
        )
    ).first()
    if row is None:
        row = MemberQuota(
            id=new_id("mq"),
            tenant_id=context.tenant_id,
            user_id=str(user_id),
            monthly_token_limit=int(limit),
            note=note[:200],
        )
        session.add(row)
    else:
        row.monthly_token_limit = int(limit)
        row.note = note[:200]
    session.flush()
    audit.log(session, action="quota.member_set", target=str(user_id), detail={"limit": int(limit)})
    return row


def list_member_quotas(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(MemberQuota).where(MemberQuota.tenant_id == context.tenant_id).order_by(MemberQuota.created_at)
    )
    return [
        {
            "user_id": row.user_id,
            "monthly_token_limit": row.monthly_token_limit,
            "used_tokens": member_usage(session, row.user_id),
            "note": row.note,
        }
        for row in rows
    ]


def set_price(
    session: Session, *, model: str, input_price_per_1k: float, output_price_per_1k: float, currency: str = "CNY"
) -> ModelPrice:
    require_role(session, "admin")
    context = require(session)
    name = str(model or "").strip()
    if not name:
        raise ValidationError("model 不能为空")
    if input_price_per_1k < 0 or output_price_per_1k < 0:
        raise ValidationError("单价不能为负")
    row = session.scalars(
        select(ModelPrice).where(ModelPrice.tenant_id == context.tenant_id, ModelPrice.model == name)
    ).first()
    if row is None:
        row = ModelPrice(
            id=new_id("pri"),
            tenant_id=context.tenant_id,
            model=name,
            input_price_per_1k=float(input_price_per_1k),
            output_price_per_1k=float(output_price_per_1k),
            currency=currency[:8] or "CNY",
        )
        session.add(row)
    else:
        row.input_price_per_1k = float(input_price_per_1k)
        row.output_price_per_1k = float(output_price_per_1k)
        row.currency = currency[:8] or "CNY"
    session.flush()
    audit.log(session, action="quota.price_set", target=name, detail={"input": input_price_per_1k, "output": output_price_per_1k})
    return row


def list_prices(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(select(ModelPrice).where(ModelPrice.tenant_id == context.tenant_id))
    return [
        {
            "model": row.model,
            "input_price_per_1k": row.input_price_per_1k,
            "output_price_per_1k": row.output_price_per_1k,
            "currency": row.currency,
        }
        for row in rows
    ]


def cost_summary(session: Session) -> dict:
    """按模型汇总 token 与折算成本；没有登记单价的模型成本记 0 并标注。"""

    require_role(session, "member")
    context = require(session)
    prices = {
        row.model: row
        for row in session.scalars(select(ModelPrice).where(ModelPrice.tenant_id == context.tenant_id))
    }
    rows = session.execute(
        select(
            UsageRecord.provider_model,
            func.sum(UsageRecord.prompt_tokens),
            func.sum(UsageRecord.completion_tokens),
            func.sum(UsageRecord.total_tokens),
            func.count(),
        )
        .where(UsageRecord.tenant_id == context.tenant_id)
        .group_by(UsageRecord.provider_model)
    ).all()

    currency = "CNY"
    by_model = []
    total_cost = 0.0
    unpriced = []
    for model, prompt, completion, total, count in rows:
        price = prices.get(model or "")
        cost = 0.0
        if price:
            cost = (int(prompt or 0) / 1000) * price.input_price_per_1k + (
                int(completion or 0) / 1000
            ) * price.output_price_per_1k
            currency = price.currency
        elif (total or 0) > 0:
            unpriced.append(model or "(unknown)")
        total_cost += cost
        by_model.append(
            {
                "model": model or "(unknown)",
                "prompt_tokens": int(prompt or 0),
                "completion_tokens": int(completion or 0),
                "total_tokens": int(total or 0),
                "calls": int(count or 0),
                "cost": round(cost, 4),
                "priced": bool(price),
            }
        )

    return {
        "currency": currency,
        "total_cost": round(total_cost, 4),
        "by_model": by_model,
        "unpriced_models": sorted(set(unpriced)),
    }


def delete_member_quota(session: Session, user_id: str) -> None:
    require_role(session, "admin")
    context = require(session)
    row = session.scalars(
        select(MemberQuota).where(
            MemberQuota.tenant_id == context.tenant_id, MemberQuota.user_id == str(user_id)
        )
    ).first()
    if not row:
        raise NotFound("该成员没有单独额度")
    session.delete(row)
    session.flush()
    audit.log(session, action="quota.member_clear", target=str(user_id))

