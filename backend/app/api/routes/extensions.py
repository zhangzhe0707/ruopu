"""技能、工具、审批与审计路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.tenant_context import require_role
from app.services import audit, extensions

router = APIRouter()


class SkillIn(BaseModel):
    key: str
    name: str = ""
    kind: str = "tool"
    description: str = ""
    risk_level: str = "low"
    input_schema: dict = Field(default_factory=dict)
    handler: str = ""
    version: str = "0.1.0"


class InvokeIn(BaseModel):
    arguments: dict = Field(default_factory=dict)


class DecisionIn(BaseModel):
    status: str
    reason: str = ""


@router.get("/skills")
def list_skills(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return extensions.list_skills(session)


@router.post("/skills")
def register_skill(
    payload: SkillIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    skill = extensions.register(
        session,
        key=payload.key,
        name=payload.name or payload.key,
        kind=payload.kind,
        description=payload.description,
        risk_level=payload.risk_level,
        input_schema=payload.input_schema,
        handler=payload.handler,
        version=payload.version,
    )
    session.commit()
    return {
        "id": skill.id,
        "key": skill.key,
        "name": skill.name,
        "risk_level": skill.risk_level,
        "kind": skill.kind,
        "version": skill.version,
        "enabled": skill.enabled,
    }


@router.patch("/skills/{key}")
def toggle_skill(
    key: str,
    payload: dict,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    skill = extensions.set_enabled(session, key, bool(payload.get("enabled", True)))
    session.commit()
    return {"key": skill.key, "enabled": skill.enabled, "status": skill.status}


@router.post("/skills/{key}/invoke")
def invoke_skill(
    key: str,
    payload: InvokeIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = extensions.invoke(session, key, payload.arguments)
    session.commit()
    return result


@router.get("/approvals")
def list_approvals(
    status: str | None = Query(default=None),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return extensions.list_approvals(session, status=status)


@router.post("/approvals/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    payload: DecisionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = extensions.decide(session, approval_id, payload.status, payload.reason)
    session.commit()
    return result


@router.get("/audit")
def list_audit(
    q: str = Query(default=""),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    # 审计是全租户、全成员的横切记录：普通成员能读，等于能看到管理员与同事的
    # 全部行为，还能凭它推测权限模型。列表与导出必须同一条门槛——
    # 只挡导出、放开列表，等于换个入口照样把数据取走。
    require_role(session, "admin")
    return audit.list_entries(session, keyword=q, since=since, until=until)
