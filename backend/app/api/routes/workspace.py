"""工作台聚合：一次请求返回首屏所需的只读数据。

只做读取与汇总，不新增业务写入；所有数据都通过既有服务函数取得，
因而天然继承它们的租户过滤与可见性规则，不在这里拼接裸查询。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.config import get_settings
from app.core.tenant_context import tenant_id
from app.models.extension import Approval
from app.models.usage import UsageRecord
from app.services import chat as chat_service
from app.services import extensions as extensions_service
from app.services import knowledge as knowledge_service
from app.services import model_gateway
from app.services import orchestration as orchestration_service
from app.services import tenant_admin
from app.services import usage as usage_service

router = APIRouter()

RECENT_SESSION_LIMIT = 5

# 运行灯带：24 小时窗口、每 15 分钟一格，共 96 格
BUCKET_MINUTES = 15
BUCKET_COUNT = 96
COMPLETED_STATUSES = {"ok", "success", "completed", "complete"}


def _next_schedule_at(schedules: list[dict]) -> str | None:
    pending = [
        item["next_run_at"]
        for item in schedules
        if item.get("enabled") and item.get("next_run_at")
    ]
    return min(pending) if pending else None


def _floor_bucket(moment: datetime) -> datetime:
    """把时刻对齐到 15 分钟桶的起点。"""

    return moment.replace(second=0, microsecond=0) - timedelta(minutes=moment.minute % BUCKET_MINUTES)


def _run_band(session: Session, now: datetime | None = None) -> list[dict]:
    """24 小时运行灯带：按当前租户聚合既有计量流水与待审批记录。

    只读聚合，不新增任何写入；租户过滤走 tenant_context，与其它查询同一套规则。
    空租户返回 96 个全零桶（前端据此显示全暗灯带），不使用任何静态图案。
    """

    current = tenant_id(session)
    moment = now or datetime.now(timezone.utc).replace(tzinfo=None)
    newest = _floor_bucket(moment)
    starts = [
        newest - timedelta(minutes=BUCKET_MINUTES * offset)
        for offset in range(BUCKET_COUNT - 1, -1, -1)
    ]
    window_start = starts[0]
    index = {start: position for position, start in enumerate(starts)}

    totals = [0] * BUCKET_COUNT
    completed = [0] * BUCKET_COUNT
    failed = [0] * BUCKET_COUNT
    pending = [0] * BUCKET_COUNT

    usage_rows = session.execute(
        select(UsageRecord.created_at, UsageRecord.status).where(
            UsageRecord.tenant_id == current,
            UsageRecord.created_at >= window_start,
        )
    ).all()
    for created_at, status in usage_rows:
        if created_at is None:
            continue
        moment_at = created_at if created_at.tzinfo is None else created_at.astimezone(timezone.utc).replace(tzinfo=None)
        position = index.get(_floor_bucket(moment_at))
        if position is None:
            continue
        totals[position] += 1
        if str(status or "").lower() in COMPLETED_STATUSES:
            completed[position] += 1
        else:
            failed[position] += 1

    approval_rows = session.execute(
        select(Approval.created_at).where(
            Approval.tenant_id == current,
            Approval.status == "pending",
            Approval.created_at >= window_start,
        )
    ).all()
    for (created_at,) in approval_rows:
        if created_at is None:
            continue
        moment_at = created_at if created_at.tzinfo is None else created_at.astimezone(timezone.utc).replace(tzinfo=None)
        position = index.get(_floor_bucket(moment_at))
        if position is None:
            continue
        pending[position] += 1

    return [
        {
            "bucket_start": start.replace(tzinfo=timezone.utc).isoformat(),
            "runs": totals[position],
            "completed": completed[position],
            "failed": failed[position],
            "pending_approvals": pending[position],
        }
        for position, start in enumerate(starts)
    ]


@router.get("/workspace/overview")
def workspace_overview(
    principal: Principal = Depends(current_principal),
    session: Session = Depends(db_session),
) -> dict:
    usage = usage_service.summary(session)
    pending = extensions_service.list_approvals(session, status="pending")
    documents = knowledge_service.list_documents(session)
    members = tenant_admin.list_members(session)
    sessions = chat_service.list_sessions(session)
    schedules = orchestration_service.list_schedules(session)

    channel = model_gateway.resolve_channel(session).public()
    channel.pop("base_url", None)
    settings = get_settings()

    return {
        "tenant": {
            "id": principal.tenant_id,
            "name": principal.tenant.name,
            "sales_mode": settings.sales_mode,
            "plan": principal.tenant.plan,
            "role": principal.role,
        },
        "usage": {
            "period": usage["period"],
            "tokens_used": usage["tokens_used"],
            "tokens_limit": usage["tokens_limit"],
            "requests": usage["requests"],
            "rpm_limit": usage["rpm_limit"],
        },
        "pending_approvals": len(pending),
        "documents": len(documents),
        "members": len(members),
        "channel": channel,
        "recent_sessions": sessions[:RECENT_SESSION_LIMIT],
        "next_schedule_at": _next_schedule_at(schedules),
        "run_band": _run_band(session),
    }
