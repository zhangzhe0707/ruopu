"""配额与成本：成员额度、模型单价、用量折算。"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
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
    own = {
        row.model: row
        for row in session.scalars(
            select(ModelPrice).where(ModelPrice.tenant_id == context.tenant_id)
        )
    }
    prices = effective_price_map(session, context.tenant_id)
    return [
        {
            "model": row.model,
            "input_price_per_1k": row.input_price_per_1k,
            "output_price_per_1k": row.output_price_per_1k,
            "currency": row.currency,
            "source": "tenant" if row.model in own else "platform_default",
        }
        for row in sorted(prices.values(), key=lambda item: item.model)
    ]


def effective_price_map(session: Session, tenant_id: str) -> dict[str, object]:
    """租户单价优先；未覆盖时，平台可选地给当前配置的模型提供参考价。

    默认参考价来自 LLM_INPUT_PRICE_PER_1K / LLM_OUTPUT_PRICE_PER_1K，
    只有两项都显式配置才生效。没有配置就保持缺失，由接口标为未定价，
    不能按模型名猜供应商账单。
    """

    prices: dict[str, object] = {
        row.model: row
        for row in session.scalars(
            select(ModelPrice).where(ModelPrice.tenant_id == tenant_id)
        )
    }
    settings = get_settings()
    if (
        settings.llm_price_configured
        and settings.llm_model
        and settings.llm_model not in prices
    ):
        prices[settings.llm_model] = SimpleNamespace(
            model=settings.llm_model,
            input_price_per_1k=settings.llm_input_price_per_1k,
            output_price_per_1k=settings.llm_output_price_per_1k,
            currency=settings.llm_price_currency,
        )
    return prices


def empty_session_usage() -> dict:
    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "requests": 0,
        "cost": 0.0,
        "currency": "CNY",
        "priced": True,
        "unpriced_models": [],
    }


def session_usage_map(session: Session, session_ids: list[str]) -> dict[str, dict]:
    """按平台任务号归集 token 与折算费用。

    用量流水里的 ``session_id`` 是 DSH 运行时自己的会话号；平台任务号记在
    ``chat_session_id``。两者不能混用，否则任务页与聊天页永远归集不到费用。
    价格口径与 /billing/summary 完全一致：租户单价优先，平台参考价兜底，
    未定价不猜价格，只把模型名列出来。
    """

    require_role(session, "member")
    context = require(session)
    ids = sorted({str(item) for item in session_ids if item})
    result: dict[str, dict] = {sid: empty_session_usage() for sid in ids}
    if not ids:
        return result

    prices = effective_price_map(session, context.tenant_id)
    rows = session.execute(
        select(
            UsageRecord.chat_session_id,
            UsageRecord.provider_model,
            func.sum(UsageRecord.prompt_tokens),
            func.sum(UsageRecord.completion_tokens),
            func.sum(UsageRecord.total_tokens),
            func.count(),
        )
        .where(
            UsageRecord.tenant_id == context.tenant_id,
            UsageRecord.chat_session_id.in_(ids),
        )
        .group_by(UsageRecord.chat_session_id, UsageRecord.provider_model)
    ).all()
    for sid, model, prompt, completion, total, calls in rows:
        entry = result.setdefault(str(sid), empty_session_usage())
        prompt_n = int(prompt or 0)
        completion_n = int(completion or 0)
        total_n = int(total or 0)
        entry["prompt_tokens"] += prompt_n
        entry["completion_tokens"] += completion_n
        entry["total_tokens"] += total_n
        entry["requests"] += int(calls or 0)
        price = prices.get(model or "")
        if price is not None:
            entry["cost"] += (prompt_n / 1000) * price.input_price_per_1k + (
                completion_n / 1000
            ) * price.output_price_per_1k
            entry["currency"] = price.currency
        elif total_n > 0:
            name = model or "(unknown)"
            if name not in entry["unpriced_models"]:
                entry["unpriced_models"].append(name)
    for entry in result.values():
        entry["cost"] = round(float(entry["cost"]), 4)
        entry["priced"] = not entry["unpriced_models"]
    return result


def cost_summary(session: Session) -> dict:
    """按模型汇总 token 与折算成本；没有登记单价的模型成本记 0 并标注。"""

    require_role(session, "member")
    context = require(session)
    own_prices = {
        row.model: row
        for row in session.scalars(select(ModelPrice).where(ModelPrice.tenant_id == context.tenant_id))
    }
    prices = effective_price_map(session, context.tenant_id)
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
                "price_source": (
                    "tenant" if (model or "") in own_prices
                    else "platform_default" if price else "missing"
                ),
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
