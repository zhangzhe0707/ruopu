"""流程编排能力域路由（FR-WF-001..012）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import flow as flow_service

router = APIRouter()


class GraphIn(BaseModel):
    nodes: list[dict] = Field(default_factory=list)
    edges: list[dict] = Field(default_factory=list)


class VersionIn(BaseModel):
    note: str = ""


class VariableIn(BaseModel):
    name: str
    type: str = "string"
    default_value: str = ""
    scope: str = "run"
    sensitive: bool = False


class NodeDefIn(BaseModel):
    kind: str
    label: str = ""
    category: str = "action"
    config_schema: dict = Field(default_factory=dict)


class DecideIn(BaseModel):
    decision: str
    reason: str = ""
    signer: str = ""


class SignoffIn(BaseModel):
    action: str = "add_signer"
    signer: str = ""
    comment: str = ""


class EscalateIn(BaseModel):
    to_user: str = ""
    reason: str = ""


class RemindIn(BaseModel):
    channel: str = "inbox"
    detail: str = ""


class RoleIn(BaseModel):
    role: str
    user_id: str
    permissions: list[str] = Field(default_factory=list)


class ReleaseIn(BaseModel):
    version_id: str = ""
    strategy: str = "all"
    percent: int = 100
    note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


# ---- 节点类型（必须在 /workflows/{workflow_id} 之前声明字面量路径）

@router.get("/workflows/node-types")
def list_node_types(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    rows = flow_service.list_node_defs(session)
    session.commit()
    return rows


@router.post("/workflows/node-types", status_code=201)
def register_node_type(
    payload: NodeDefIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.register_node_def(
        session,
        kind=payload.kind,
        label=payload.label,
        category=payload.category,
        config_schema=payload.config_schema,
    )
    session.commit()
    return row


# ---- 人工任务

@router.get("/workflows/tasks")
def list_tasks(
    status: str = Query(default=""),
    run_id: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return flow_service.list_tasks(session, status=status, run_id=run_id)


@router.get("/workflows/tasks/{task_id}")
def get_task(
    task_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return flow_service.task_row(session, flow_service._task(session, task_id))


@router.post("/workflows/tasks/{task_id}/decide")
def decide_task(
    task_id: str,
    payload: DecideIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.decide_task(
        session, task_id, decision=payload.decision, reason=payload.reason, signer=payload.signer
    )
    session.commit()
    return row


@router.post("/workflows/tasks/{task_id}/signoff")
def signoff_task(
    task_id: str,
    payload: SignoffIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.signoff(
        session, task_id, action=payload.action, signer=payload.signer, comment=payload.comment
    )
    session.commit()
    return row


@router.post("/workflows/tasks/{task_id}/escalate")
def escalate_task(
    task_id: str,
    payload: EscalateIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.escalate_task(session, task_id, to_user=payload.to_user, reason=payload.reason)
    session.commit()
    return row


@router.post("/workflows/tasks/{task_id}/remind")
def remind_task(
    task_id: str,
    payload: RemindIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.remind_task(session, task_id, channel=payload.channel, detail=payload.detail)
    session.commit()
    return row


# ---- 运行控制

@router.post("/workflows/runs/{run_id}/suspend")
def suspend_run(
    run_id: str,
    payload: ReasonIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.suspend_run(session, run_id, reason=payload.reason)
    session.commit()
    return row


@router.post("/workflows/runs/{run_id}/resume")
def resume_run(
    run_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.resume_run(session, run_id)
    session.commit()
    return row


@router.post("/workflows/runs/{run_id}/terminate")
def terminate_run(
    run_id: str,
    payload: ReasonIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.terminate_run(session, run_id, reason=payload.reason)
    session.commit()
    return row


@router.post("/workflows/runs/{run_id}/compensate")
def compensate_run(
    run_id: str,
    payload: ReasonIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.compensate_run(session, run_id, reason=payload.reason)
    session.commit()
    return row


@router.get("/workflows/runs/{run_id}/trace")
def get_trace(
    run_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return flow_service.get_trace(session, run_id)


@router.post("/workflows/runs/{run_id}/replay")
def replay_trace(
    run_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.replay_trace(session, run_id)
    session.commit()
    return row


# ---- 图、版本、变量、角色、发布

@router.get("/workflows/{workflow_id}/graph")
def get_graph(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return flow_service.get_graph(session, workflow_id)


@router.put("/workflows/{workflow_id}/graph")
def save_graph(
    workflow_id: str,
    payload: GraphIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.save_graph(session, workflow_id, nodes=payload.nodes, edges=payload.edges)
    session.commit()
    return row


@router.get("/workflows/{workflow_id}/versions")
def list_versions(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return flow_service.list_versions(session, workflow_id)


@router.post("/workflows/{workflow_id}/versions", status_code=201)
def create_version(
    workflow_id: str,
    payload: VersionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.create_version(session, workflow_id, note=payload.note)
    session.commit()
    return row


@router.get("/workflows/{workflow_id}/variables")
def list_variables(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return flow_service.list_variables(session, workflow_id)


@router.put("/workflows/{workflow_id}/variables")
def upsert_variable(
    workflow_id: str,
    payload: VariableIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.upsert_variable(
        session,
        workflow_id,
        name=payload.name,
        type=payload.type,
        default_value=payload.default_value,
        scope=payload.scope,
        sensitive=payload.sensitive,
    )
    session.commit()
    return row


@router.get("/workflows/{workflow_id}/roles")
def list_roles(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return flow_service.list_roles(session, workflow_id)


@router.post("/workflows/{workflow_id}/roles", status_code=201)
def assign_role(
    workflow_id: str,
    payload: RoleIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.assign_role(
        session, workflow_id, role=payload.role, user_id=payload.user_id,
        permissions=payload.permissions,
    )
    session.commit()
    return row


@router.get("/workflows/{workflow_id}/releases")
def list_releases(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return flow_service.list_releases(session, workflow_id)


@router.post("/workflows/{workflow_id}/release", status_code=201)
def create_release(
    workflow_id: str,
    payload: ReleaseIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.create_release(
        session, workflow_id, version_id=payload.version_id, strategy=payload.strategy,
        percent=payload.percent, note=payload.note,
    )
    session.commit()
    return row


@router.post("/workflows/{workflow_id}/rollback")
def rollback(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = flow_service.rollback(session, workflow_id)
    session.commit()
    return row


@router.get("/workflows/{workflow_id}/run-states")
def list_run_states(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return flow_service.list_run_states(session, workflow_id)
