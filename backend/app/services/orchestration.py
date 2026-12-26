"""多智能体编排与定时任务执行。"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import db
from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import TenantContext, bound, require, require_role
from app.models.orchestration import (
    Schedule,
    ScheduleRun,
    Workflow,
    WorkflowNodeRun,
    WorkflowRun,
)
from app.services import agent_client, audit, cron

MODES = {"sequential", "parallel", "supervisor"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def workflow_row(workflow: Workflow) -> dict:
    steps = json.loads(workflow.definition or "[]")
    return {
        "id": workflow.id,
        "name": workflow.name,
        "mode": workflow.mode,
        "step_count": len(steps),
        "steps": steps,
        "enabled": workflow.enabled,
        "created_at": workflow.created_at.isoformat(),
    }


def create_workflow(session: Session, *, name: str, mode: str, steps: list[dict]) -> Workflow:
    require_role(session, "admin")
    context = require(session)
    mode = (mode or "sequential").strip().lower()
    if mode not in MODES:
        raise ValidationError("mode 只能是 sequential / parallel / supervisor")
    if not steps:
        raise ValidationError("steps 不能为空")
    normalized = []
    for index, step in enumerate(steps):
        instruction = str(step.get("instruction") or "").strip()
        if not instruction:
            raise ValidationError(f"第 {index + 1} 个步骤缺少 instruction")
        normalized.append(
            {
                "key": str(step.get("key") or f"step_{index + 1}"),
                "agent_key": str(step.get("agent_key") or "default"),
                "instruction": instruction,
            }
        )

    workflow = Workflow(
        id=new_id("wfl"),
        tenant_id=context.tenant_id,
        name=(name or "未命名编排")[:160],
        mode=mode,
        definition=json.dumps(normalized, ensure_ascii=False),
        enabled=True,
        created_by=context.user_id,
    )
    session.add(workflow)
    session.flush()
    audit.log(session, action="workflow.create", target=workflow.id, detail={"mode": mode, "steps": len(normalized)})
    return workflow


def list_workflows(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Workflow).where(Workflow.tenant_id == context.tenant_id).order_by(Workflow.created_at.desc())
    )
    return [workflow_row(row) for row in rows]


def get_workflow(session: Session, workflow_id: str) -> Workflow:
    context = require(session)
    row = session.scalars(
        select(Workflow).where(Workflow.id == str(workflow_id), Workflow.tenant_id == context.tenant_id)
    ).first()
    if not row:
        raise NotFound("编排不存在")
    return row


def _run_node(session: Session, node_run: WorkflowNodeRun, prompt: str) -> WorkflowNodeRun:
    node_run.status = "running"
    # 故意不在此处 flush：SQLite 下写入会开启写事务，若在模型调用期间一直持有会阻塞其它节点
    try:
        result = agent_client.run_turn(session, prompt, agent_key=node_run.agent_key, title=node_run.node_key)
        node_run.status = "succeeded"
        node_run.output = result.reply
        node_run.executor = result.executor
        if result.note:
            node_run.error = result.note[:600]
    except Exception as exc:  # noqa: BLE001
        node_run.status = "failed"
        node_run.error = str(exc)[:600]
    node_run.finished_at = _now()
    session.flush()
    return node_run


def run_workflow(session: Session, workflow_id: str, input_text: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    workflow = get_workflow(session, workflow_id)
    steps = json.loads(workflow.definition or "[]")

    run = WorkflowRun(
        id=new_id("wrun"),
        tenant_id=context.tenant_id,
        workflow_id=workflow.id,
        status="running",
        input_text=str(input_text or ""),
        artifacts="[]",
    )
    session.add(run)
    session.flush()
    audit.log(session, action="workflow.run", target=workflow.id, detail={"run_id": run.id, "mode": workflow.mode})

    artifacts: list[dict] = []
    failure = ""

    if workflow.mode == "parallel":
        # 并行节点各自开独立会话写库；先把运行记录提交，避免主会话持写锁
        session.commit()
        results = _run_parallel(context, run, steps, input_text)
        artifacts.extend(results)
        failure = next((item["error"] for item in results if item["status"] == "failed"), "")
        run = session.get(WorkflowRun, run.id) or run
    else:
        context_text = str(input_text or "")
        for index, step in enumerate(steps):
            node = WorkflowNodeRun(
                id=new_id("wnode"),
                tenant_id=context.tenant_id,
                run_id=run.id,
                node_key=step["key"],
                agent_key=step.get("agent_key", "default"),
                instruction=step["instruction"],
                status="pending",
                ordinal=index,
            )
            session.add(node)
            session.flush()
            prompt = step["instruction"]
            if context_text:
                prompt = f"{step['instruction']}\n\n【上游产出】\n{context_text}"
            _run_node(session, node, prompt)
            artifacts.append({"node_key": node.node_key, "status": node.status, "output": node.output,
                              "executor": node.executor, "error": node.error})
            if node.status != "succeeded":
                failure = node.error or "节点执行失败"
                break
            context_text = node.output

    run.status = "failed" if failure else "succeeded"
    run.error = failure[:600]
    run.artifacts = json.dumps(artifacts, ensure_ascii=False)
    run.finished_at = _now()
    session.flush()
    audit.log(
        session,
        action="workflow.finish",
        target=workflow.id,
        status=run.status,
        detail={"run_id": run.id, "nodes": len(artifacts)},
    )
    return run_row(run, artifacts)


def _run_parallel(context: TenantContext, run: WorkflowRun, steps: list[dict], input_text: str) -> list[dict]:
    """并行拓扑：每个节点独立会话并发执行，结果汇总回主会话。"""

    def worker(step: dict, index: int) -> dict:
        with db.session_scope() as inner:
            with bound(inner, TenantContext(tenant_id=context.tenant_id, user_id=context.user_id, role=context.role)):
                node = WorkflowNodeRun(
                    id=new_id("wnode"),
                    tenant_id=context.tenant_id,
                    run_id=run.id,
                    node_key=step["key"],
                    agent_key=step.get("agent_key", "default"),
                    instruction=step["instruction"],
                    status="pending",
                    ordinal=index,
                )
                inner.add(node)
                inner.flush()
                # 先把节点记录提交掉，避免在执行（可能数秒的模型调用）期间一直占着写锁
                inner.commit()
                prompt = step["instruction"]
                if input_text:
                    prompt = f"{step['instruction']}\n\n【输入】\n{input_text}"
                _run_node(inner, node, prompt)
                return {
                    "node_key": node.node_key,
                    "status": node.status,
                    "output": node.output,
                    "executor": node.executor,
                    "error": node.error,
                }

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(steps)))) as pool:
        futures = [pool.submit(worker, step, index) for index, step in enumerate(steps)]
        return [future.result() for future in futures]


def run_row(run: WorkflowRun, artifacts: list[dict]) -> dict:
    return {
        "id": run.id,
        "workflow_id": run.workflow_id,
        "status": run.status,
        "error": run.error,
        "artifacts": artifacts,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def list_runs(session: Session, workflow_id: str) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(WorkflowRun)
        .where(WorkflowRun.tenant_id == context.tenant_id, WorkflowRun.workflow_id == str(workflow_id))
        .order_by(WorkflowRun.created_at.desc())
    )
    return [run_row(row, json.loads(row.artifacts or "[]")) for row in rows]


def create_schedule(
    session: Session,
    *,
    name: str,
    expression: str,
    prompt: str,
    agent_key: str = "default",
    retries: int = 1,
    timeout_seconds: int = 120,
) -> Schedule:
    require_role(session, "admin")
    context = require(session)
    if not str(prompt or "").strip():
        raise ValidationError("prompt 不能为空")
    next_at = cron.next_run(expression)
    row = Schedule(
        id=new_id("sch"),
        tenant_id=context.tenant_id,
        name=(name or "定时任务")[:160],
        cron=expression.strip(),
        prompt=str(prompt),
        agent_key=agent_key or "default",
        enabled=True,
        retries=max(0, min(int(retries), 5)),
        timeout_seconds=max(5, min(int(timeout_seconds), 900)),
        next_run_at=next_at,
        created_by=context.user_id,
    )
    session.add(row)
    session.flush()
    audit.log(session, action="schedule.create", target=row.id, detail={"cron": row.cron, "next": next_at.isoformat()})
    return row


def schedule_row(row: Schedule) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "cron": row.cron,
        "prompt": row.prompt,
        "agent_key": row.agent_key,
        "enabled": row.enabled,
        "retries": row.retries,
        "timeout_seconds": row.timeout_seconds,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
    }


def list_schedules(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Schedule).where(Schedule.tenant_id == context.tenant_id).order_by(Schedule.created_at.desc())
    )
    return [schedule_row(row) for row in rows]


def get_schedule(session: Session, schedule_id: str) -> Schedule:
    context = require(session)
    row = session.scalars(
        select(Schedule).where(Schedule.id == str(schedule_id), Schedule.tenant_id == context.tenant_id)
    ).first()
    if not row:
        raise NotFound("定时任务不存在")
    return row


def execute_schedule(session: Session, schedule: Schedule) -> dict:
    """执行一次：按 retries 重试，每一步都写运行历史。"""

    attempts: list[dict] = []
    success = False
    for attempt in range(1, schedule.retries + 2):
        run = ScheduleRun(
            id=new_id("srun"),
            tenant_id=schedule.tenant_id,
            schedule_id=schedule.id,
            status="running",
            attempt=attempt,
            executor="runtime",
        )
        session.add(run)
        session.flush()
        try:
            result = agent_client.run_turn(
                session, schedule.prompt, agent_key=schedule.agent_key, title=f"定时任务 {schedule.name}"
            )
            run.status = "succeeded"
            run.output = result.reply
            run.executor = result.executor
            success = True
        except Exception as exc:  # noqa: BLE001
            run.status = "failed"
            run.error = str(exc)[:600]
        run.finished_at = _now()
        schedule.last_run_at = run.finished_at
        session.flush()
        attempts.append(
            {
                "run_id": run.id,
                "attempt": attempt,
                "status": run.status,
                "executor": run.executor,
                "error": run.error,
                "output": run.output[:200],
            }
        )
        if success:
            break

    try:
        schedule.next_run_at = cron.next_run(schedule.cron, after=_now())
    except ValidationError:
        schedule.next_run_at = None
    session.flush()
    audit.log(
        session,
        action="schedule.run",
        target=schedule.id,
        status="ok" if success else "failed",
        detail={"attempts": len(attempts)},
    )
    return {"schedule_id": schedule.id, "ok": success, "attempts": attempts}


def run_now(session: Session, schedule_id: str) -> dict:
    require_role(session, "admin")
    schedule = get_schedule(session, schedule_id)
    return execute_schedule(session, schedule)


def list_schedule_runs(session: Session, schedule_id: str) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(ScheduleRun)
        .where(ScheduleRun.tenant_id == context.tenant_id, ScheduleRun.schedule_id == str(schedule_id))
        .order_by(ScheduleRun.created_at.desc())
    )
    return [
        {
            "id": row.id,
            "attempt": row.attempt,
            "status": row.status,
            "executor": row.executor,
            "error": row.error,
            "output": row.output[:400],
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def due_schedules(session: Session) -> list[Schedule]:
    # tenant-scoped-by: 全局到期扫描，本就跨租户；调用方 services/scheduler.py
    # 在 system_scope 下调用，并在逐条执行时 bound() 到该调度的租户。
    now = _now()
    stmt = select(Schedule).where(
        Schedule.enabled.is_(True),
        Schedule.next_run_at.is_not(None),
        Schedule.next_run_at <= now,
    )
    return list(session.scalars(stmt))
