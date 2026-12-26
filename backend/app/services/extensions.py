"""技能与工具注册表、调用执行与审批闸门。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.extension import Approval, Skill, ToolCall
from app.services import audit, knowledge

RISK_LEVELS = {"low", "medium", "high"}


def _echo(_session: Session, arguments: dict) -> dict:
    return {"echo": arguments}


def _knowledge_search(session: Session, arguments: dict) -> dict:
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise ValidationError("knowledge.search 需要 query 参数")
    return knowledge.search(session, query, top_k=int(arguments.get("top_k") or 5))


def _sandbox_run(_session: Session, arguments: dict) -> dict:
    """工具形式的沙箱执行：与开发者接口共用同一个执行器，结果字段一致。"""

    from app.services import sandbox as sandbox_service

    return sandbox_service.execute(
        str(arguments.get("language") or "python"),
        str(arguments.get("code") or ""),
    ).as_dict()


BUILTIN_HANDLERS: dict[str, Callable[[Session, dict], dict]] = {
    "echo": _echo,
    "knowledge.search": _knowledge_search,
    "sandbox.run": _sandbox_run,
}


def _row(skill: Skill) -> dict:
    return {
        "id": skill.id,
        "key": skill.key,
        "name": skill.name,
        "kind": skill.kind,
        "version": skill.version,
        "description": skill.description,
        "risk_level": skill.risk_level,
        "status": skill.status,
        "source": skill.source,
        "enabled": skill.enabled,
        "input_schema": json.loads(skill.input_schema or "{}"),
        "created_at": skill.created_at.isoformat(),
    }


def register(
    session: Session,
    *,
    key: str,
    name: str,
    kind: str = "tool",
    description: str = "",
    risk_level: str = "low",
    input_schema: dict | None = None,
    handler: str = "",
    version: str = "0.1.0",
    source: str = "custom",
) -> Skill:
    require_role(session, "admin")
    context = require(session)
    key = str(key or "").strip()
    if not key or not all(ch.isalnum() or ch in "._-" for ch in key):
        raise ValidationError("key 只能包含字母、数字、点、下划线与短横线")
    if kind not in {"skill", "tool"}:
        raise ValidationError("kind 只能是 skill 或 tool")
    if risk_level not in RISK_LEVELS:
        raise ValidationError("risk_level 只能是 low / medium / high")

    existing = session.scalars(
        select(Skill).where(Skill.tenant_id == context.tenant_id, Skill.key == key)
    ).first()
    if existing:
        # 版本升级：同名 key 直接覆盖实现与元数据
        existing.name = name[:160]
        existing.kind = kind
        existing.description = description[:600]
        existing.risk_level = risk_level
        existing.input_schema = json.dumps(input_schema or {}, ensure_ascii=False)
        existing.handler = handler or existing.handler
        existing.version = version
        session.flush()
        audit.log(session, action="skill.update", target=key, detail={"version": version})
        return existing

    skill = Skill(
        id=new_id("skl"),
        tenant_id=context.tenant_id,
        key=key,
        name=name[:160] or key,
        kind=kind,
        version=version,
        description=description[:600],
        risk_level=risk_level,
        status="enabled",
        source=source,
        input_schema=json.dumps(input_schema or {}, ensure_ascii=False),
        handler=handler,
        enabled=True,
        created_by=context.user_id,
    )
    session.add(skill)
    session.flush()
    audit.log(session, action="skill.register", target=key, detail={"risk_level": risk_level, "kind": kind})
    return skill


def list_skills(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Skill).where(Skill.tenant_id == context.tenant_id).order_by(Skill.created_at)
    )
    return [_row(skill) for skill in rows]


def get_skill(session: Session, key: str) -> Skill:
    context = require(session)
    skill = session.scalars(
        select(Skill).where(Skill.tenant_id == context.tenant_id, Skill.key == str(key))
    ).first()
    if not skill:
        raise NotFound(f"未注册的工具：{key}")
    return skill


def set_enabled(session: Session, key: str, enabled: bool) -> Skill:
    require_role(session, "admin")
    skill = get_skill(session, key)
    skill.enabled = bool(enabled)
    skill.status = "enabled" if enabled else "disabled"
    session.flush()
    audit.log(session, action="skill.toggle", target=key, detail={"enabled": bool(enabled)})
    return skill


def invoke(session: Session, key: str, arguments: dict) -> dict:
    """调用工具：高风险先建审批单并中断，低风险直接执行。"""

    require_role(session, "member")
    context = require(session)
    skill = get_skill(session, key)
    if not skill.enabled:
        audit.log(session, action="tool.invoke.blocked", target=key, status="denied", detail="工具已停用")
        raise Conflict(f"工具 {key} 已停用")

    call = ToolCall(
        id=new_id("cal"),
        tenant_id=context.tenant_id,
        skill_key=skill.key,
        actor_id=context.user_id,
        arguments=json.dumps(arguments or {}, ensure_ascii=False),
        status="pending",
    )
    session.add(call)
    session.flush()
    audit.log(
        session,
        action="tool.invoke",
        target=skill.key,
        detail={"arguments": arguments, "risk": skill.risk_level, "call_id": call.id},
    )

    if skill.risk_level == "high":
        approval = Approval(
            id=new_id("apr"),
            tenant_id=context.tenant_id,
            tool_call_id=call.id,
            skill_key=skill.key,
            action=f"调用高风险工具 {skill.key}",
            status="pending",
            requested_by=context.user_id,
        )
        session.add(approval)
        call.approval_id = approval.id
        call.status = "awaiting_approval"
        session.flush()
        audit.log(
            session,
            action="approval.request",
            target=skill.key,
            status="pending",
            detail={"approval_id": approval.id, "call_id": call.id},
        )
        return {
            "status": "pending_approval",
            "approval_id": approval.id,
            "tool_call_id": call.id,
            "skill_key": skill.key,
            "message": "该工具为高风险，需管理员审批后才会执行",
        }

    return _execute(session, skill, call, arguments)


def _execute(session: Session, skill: Skill, call: ToolCall, arguments: dict) -> dict:
    handler = BUILTIN_HANDLERS.get(skill.handler or skill.key)
    if handler is None:
        call.status = "failed"
        call.error = f"没有可用的执行实现：{skill.handler or skill.key}"
        call.finished_at = datetime.now(timezone.utc)
        session.flush()
        audit.log(session, action="tool.execute", target=skill.key, status="failed", detail=call.error)
        raise ValidationError(call.error)

    try:
        result = handler(session, arguments)
    except Exception as exc:  # noqa: BLE001
        call.status = "failed"
        call.error = str(exc)[:600]
        call.finished_at = datetime.now(timezone.utc)
        session.flush()
        audit.log(session, action="tool.execute", target=skill.key, status="failed", detail=str(exc))
        raise

    call.status = "executed"
    call.result = json.dumps(result, ensure_ascii=False)[:4000]
    call.finished_at = datetime.now(timezone.utc)
    session.flush()
    audit.log(session, action="tool.execute", target=skill.key, status="ok", detail={"call_id": call.id})
    return {"status": "executed", "tool_call_id": call.id, "skill_key": skill.key, "result": result}


def list_approvals(session: Session, *, status: str | None = None) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(Approval).where(Approval.tenant_id == context.tenant_id)
    if status:
        stmt = stmt.where(Approval.status == status)
    rows = session.scalars(stmt.order_by(Approval.created_at.desc()))
    return [
        {
            "id": row.id,
            "tool_call_id": row.tool_call_id,
            "skill_key": row.skill_key,
            "action": row.action,
            "status": row.status,
            "requested_by": row.requested_by,
            "requested_at": row.created_at.isoformat(),
            "decided_by": row.decided_by,
            "reason": row.reason,
        }
        for row in rows
    ]


def decide(session: Session, approval_id: str, decision: str, reason: str = "") -> dict:
    """审批：批准则继续执行，拒绝则终止并留痕。"""

    require_role(session, "admin")
    context = require(session)
    approval = session.scalars(
        select(Approval).where(Approval.tenant_id == context.tenant_id, Approval.id == str(approval_id))
    ).first()
    if not approval:
        raise NotFound("审批单不存在")
    if approval.status != "pending":
        raise Conflict(f"审批单已处理：{approval.status}")

    decision = str(decision or "").strip().lower()
    if decision not in {"approved", "rejected"}:
        raise ValidationError("decision 只能是 approved 或 rejected")

    call = session.get(ToolCall, approval.tool_call_id)
    approval.status = decision
    approval.decided_by = context.user_id
    approval.decided_at = datetime.now(timezone.utc)
    approval.reason = reason[:400]
    audit.log(
        session,
        action="approval.decide",
        target=approval.skill_key,
        status=decision,
        detail={"approval_id": approval.id, "reason": reason},
    )

    if decision == "rejected":
        if call:
            call.status = "rejected"
            call.error = reason or "审批被拒绝"
            call.finished_at = datetime.now(timezone.utc)
        session.flush()
        return {"status": "rejected", "approval_id": approval.id, "tool_call_id": approval.tool_call_id}

    if not call:
        raise NotFound("对应的工具调用不存在")
    skill = get_skill(session, approval.skill_key)
    arguments = json.loads(call.arguments or "{}")
    executed = _execute(session, skill, call, arguments)
    return {**executed, "approval_id": approval.id}
