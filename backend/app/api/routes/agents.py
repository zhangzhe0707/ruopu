"""多智能体协同能力域路由（FR-MA-001..008）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import multi_agent

router = APIRouter()


class AgentIn(BaseModel):
    key: str
    name: str = ""
    role: str = ""
    description: str = ""
    system_prompt: str = ""
    tools: list[str] = Field(default_factory=list)
    status: str = "active"


class PlanIn(BaseModel):
    goal: str
    steps: list[dict] = Field(default_factory=list)


class PlanRunIn(BaseModel):
    input: str = ""


class MessageIn(BaseModel):
    sender: str
    recipient: str = "all"
    kind: str = "note"
    content: str
    refs: list[str] = Field(default_factory=list)


class ConflictIn(BaseModel):
    run_id: str
    topic: str
    positions: list[dict] = Field(default_factory=list)


class ResolveIn(BaseModel):
    resolution: str


class TakeoverIn(BaseModel):
    action: str = "take"
    agent_key: str = ""
    reason: str = ""


class ValidateIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    output: dict | list | str | int | float | bool | None = None
    schema_: dict | None = Field(default=None, alias="schema")
    tool_call_id: str = ""


# ---- 字面量路径先声明，避免被 /agents/{key} 吞掉

@router.get("/agents/plans")
def list_plans(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return multi_agent.list_plans(session)


@router.post("/agents/plans", status_code=201)
def create_plan(
    payload: PlanIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.create_plan(session, goal=payload.goal, steps=payload.steps)
    session.commit()
    return row


@router.post("/agents/plans/{plan_id}/run")
def run_plan(
    plan_id: str,
    payload: PlanRunIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.run_plan(session, plan_id, input_text=payload.input)
    session.commit()
    return row


@router.get("/agents/assignments")
def list_assignments(
    run_id: str = Query(default=""),
    plan_id: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return multi_agent.list_assignments(session, run_id=run_id, plan_id=plan_id)


@router.get("/agents/conflicts")
def list_conflicts(
    status: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return multi_agent.list_conflicts(session, status=status)


@router.post("/agents/conflicts", status_code=201)
def create_conflict(
    payload: ConflictIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.create_conflict(
        session, run_id=payload.run_id, topic=payload.topic, positions=payload.positions
    )
    session.commit()
    return row


@router.post("/agents/conflicts/{conflict_id}/resolve")
def resolve_conflict(
    conflict_id: str,
    payload: ResolveIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.resolve_conflict(session, conflict_id, resolution=payload.resolution)
    session.commit()
    return row


@router.get("/agents/runs/{run_id}/messages")
def list_messages(
    run_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return multi_agent.list_messages(session, run_id)


@router.post("/agents/runs/{run_id}/messages", status_code=201)
def post_message(
    run_id: str,
    payload: MessageIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.post_message(
        session,
        run_id,
        sender=payload.sender,
        recipient=payload.recipient,
        kind=payload.kind,
        content=payload.content,
        refs=payload.refs,
    )
    session.commit()
    return row


@router.post("/agents/runs/{run_id}/takeover")
def takeover(
    run_id: str,
    payload: TakeoverIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.takeover(
        session, run_id, action=payload.action, agent_key=payload.agent_key, reason=payload.reason
    )
    session.commit()
    return row


@router.get("/agents/runs/{run_id}/metrics")
def view_metrics(
    run_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.view_metrics(session, run_id)
    session.commit()
    return row


@router.post("/skills/{key}/validate")
def validate_tool(
    key: str,
    payload: ValidateIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.validate_tool(
        session, key, output=payload.output, schema=payload.schema_,
        tool_call_id=payload.tool_call_id,
    )
    session.commit()
    return row


@router.get("/agents")
def list_agents(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return multi_agent.list_agents(session)


@router.post("/agents", status_code=201)
def create_agent(
    payload: AgentIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = multi_agent.create_agent(
        session,
        key=payload.key,
        name=payload.name,
        role=payload.role,
        description=payload.description,
        system_prompt=payload.system_prompt,
        tools=payload.tools,
        status=payload.status,
    )
    session.commit()
    return row


@router.get("/agents/{key}")
def get_agent(
    key: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return multi_agent.agent_row(multi_agent.get_agent(session, key))
