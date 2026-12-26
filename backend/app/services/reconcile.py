"""对账：把崩溃遗留的悬挂回合收敛成「可读的失败」。

判定依据只有一个：`runtime_turns` 里仍是 pending/running，且心跳（没有心跳时用
started_at / created_at）早于阈值。阈值必须远大于心跳间隔，否则会误伤正在进行
的长回合——这是本模块唯一的危险面，因此阈值只从配置或显式参数来，不猜。

幂等：第一次收敛后回合进入终态，第二次扫描自然为空；占位消息也只在「会话最后
一条不是 assistant/tool」时补，因此重复执行不会堆消息。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import new_id
from app.core.tenant_context import TenantContext, bound, cross_tenant
from app.models.conversation import ChatMessage
from app.models.runtime_turn import RuntimeTurn
from app.services import audit
from app.services import runtime_turns as turn_service

REASON = "回合在执行中中断（运行时重启或进程崩溃），请重试"


def _ensure_failure_placeholder(session: Session, *, tenant_id: str, session_id: str, error: str) -> bool:
    """会话若停在用户提问上，补一条失败占位，避免前端看到空白。"""

    messages = list(
        session.scalars(
            select(ChatMessage)
            .where(ChatMessage.tenant_id == str(tenant_id), ChatMessage.session_id == str(session_id))
            .order_by(ChatMessage.seq)
        )
    )
    if not messages:
        return False
    last = messages[-1]
    if last.role in ("assistant", "tool"):
        return False
    if last.role == "user" and last.status in ("pending", "running"):
        last.status = "failed"
    session.add(
        ChatMessage(
            id=new_id("msg"),
            tenant_id=str(tenant_id),
            session_id=str(session_id),
            seq=int(last.seq or 0) + 1,
            role="assistant",
            content="",
            channel="",
            transport="runtime",
            citations="[]",
            tool_events="[]",
            status="failed",
            error=str(error)[:600],
        )
    )
    session.flush()
    return True


def reconcile_tenant(
    session: Session,
    *,
    tenant_id: str,
    threshold_seconds: int,
    actor: str = "system",
) -> dict:
    """收敛单个租户的悬挂回合。"""

    stale = turn_service.list_unfinished(
        session,
        tenant_id=tenant_id,
        older_than_seconds=int(threshold_seconds),
    )
    fixed: list[str] = []
    placeholders = 0
    for row in stale:
        turn_service.finish(session, row.turn_id, tenant_id=tenant_id, status="failed", error=REASON)
        if _ensure_failure_placeholder(session, tenant_id=tenant_id, session_id=row.session_id, error=REASON):
            placeholders += 1
        fixed.append(row.turn_id)

    if fixed:
        # 审计写入依赖租户上下文；启动路径没有用户会话，这里显式绑定
        with bound(session, TenantContext(tenant_id=str(tenant_id), via="reconcile")):
            audit.log(
                session,
                action="runtime.reconcile",
                target=str(tenant_id),
                status="failed",
                detail={
                    "turns": len(fixed),
                    "placeholders": placeholders,
                    "threshold_seconds": int(threshold_seconds),
                    "actor": actor,
                },
            )
        session.commit()

    return {
        "tenant_id": str(tenant_id),
        "reconciled": len(fixed),
        "placeholders": placeholders,
        "turn_ids": fixed[:20],
        "threshold_seconds": int(threshold_seconds),
    }


@cross_tenant
def reconcile_all(session: Session, *, threshold_seconds: int, actor: str = "startup") -> dict:
    """启动路径：扫所有存在未终态回合的租户。"""

    tenant_ids = list(
        session.scalars(
            select(RuntimeTurn.tenant_id)
            .where(RuntimeTurn.status.in_(("pending", "running")))
            .distinct()
        )
    )
    details = [
        reconcile_tenant(session, tenant_id=tenant_id, threshold_seconds=threshold_seconds, actor=actor)
        for tenant_id in tenant_ids
    ]
    return {
        "tenants": len(details),
        "reconciled": sum(item["reconciled"] for item in details),
        "placeholders": sum(item["placeholders"] for item in details),
        "details": details,
    }
