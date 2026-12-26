"""编排与定时任务路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import orchestration
from app.services import flow as flow_service

router = APIRouter()


class WorkflowStep(BaseModel):
    key: str = ""
    agent_key: str = "default"
    instruction: str


class WorkflowIn(BaseModel):
    name: str
    mode: str = "sequential"
    steps: list[WorkflowStep] = Field(default_factory=list)


class RunIn(BaseModel):
    input: str = ""


class ScheduleIn(BaseModel):
    name: str
    cron: str
    prompt: str
    agent_key: str = "default"
    retries: int = 1
    timeout_seconds: int = 120


class SchedulePatch(BaseModel):
    enabled: bool | None = None
    cron: str | None = None
    prompt: str | None = None
    retries: int | None = None


@router.get("/workflows")
def list_workflows(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return orchestration.list_workflows(session)


@router.post("/workflows")
def create_workflow(
    payload: WorkflowIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    workflow = orchestration.create_workflow(
        session,
        name=payload.name,
        mode=payload.mode,
        steps=[step.model_dump() for step in payload.steps],
    )
    session.commit()
    return orchestration.workflow_row(workflow)


@router.post("/workflows/{workflow_id}/run")
def run_workflow(
    workflow_id: str,
    payload: RunIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    # 有图时走图引擎；没有图保持既有 sequential / parallel / supervisor 语义
    result = flow_service.start_run(session, workflow_id, payload.input)
    if result is None:
        result = orchestration.run_workflow(session, workflow_id, payload.input)
    session.commit()
    return result


@router.get("/workflows/{workflow_id}/runs")
def list_runs(
    workflow_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return orchestration.list_runs(session, workflow_id)


@router.get("/schedules")
def list_schedules(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return orchestration.list_schedules(session)


@router.post("/schedules")
def create_schedule(
    payload: ScheduleIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = orchestration.create_schedule(
        session,
        name=payload.name,
        expression=payload.cron,
        prompt=payload.prompt,
        agent_key=payload.agent_key,
        retries=payload.retries,
        timeout_seconds=payload.timeout_seconds,
    )
    session.commit()
    return orchestration.schedule_row(row)


@router.patch("/schedules/{schedule_id}")
def patch_schedule(
    schedule_id: str,
    payload: SchedulePatch,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    from app.core.errors import ValidationError
    from app.services import cron

    row = orchestration.get_schedule(session, schedule_id)
    if payload.enabled is not None:
        row.enabled = bool(payload.enabled)
    if payload.cron:
        row.cron = payload.cron.strip()
        row.next_run_at = cron.next_run(payload.cron)
    if payload.prompt is not None:
        row.prompt = payload.prompt
    if payload.retries is not None:
        if payload.retries < 0 or payload.retries > 5:
            raise ValidationError("retries 必须在 0-5 之间")
        row.retries = int(payload.retries)
    session.commit()
    return orchestration.schedule_row(row)


@router.post("/schedules/{schedule_id}/run")
def run_schedule_now(
    schedule_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = orchestration.run_now(session, schedule_id)
    session.commit()
    return result


@router.get("/schedules/{schedule_id}/runs")
def list_schedule_runs(
    schedule_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return orchestration.list_schedule_runs(session, schedule_id)
