"""多智能体协同服务（FR-MA-001..008）。

边界：
- 智能体不是第二个内核：每个分派仍通过 agent_client 走平台网关与 DSH。
- 并行只按依赖分层并发；同层之内互不等待，跨层严格等待上游完成。
- 冲突不做语义猜测：计划步骤可以声明 `claims`（键值主张），同一 run 内
  同一主张出现不同取值时生成冲突记录，由人裁决。
- 人工接管只改变协作状态（登记接管人与时间），不改变 DSH 内核行为。
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import db
from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import TenantContext, bound, require, require_role
from app.models.agents import (
    Agent,
    AgentAssignment,
    AgentConflict,
    AgentMessage,
    AgentMetric,
    AgentPlan,
    AgentTakeover,
    ToolValidation,
)
from app.models.extension import Skill
from app.services import agent_client, audit

KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
AGENT_STATUSES = {"active", "disabled"}
MAX_STEPS = 40


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(text: str | None, default):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return default


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def agent_row(row: Agent) -> dict:
    return {
        "key": row.key,
        "name": row.name,
        "role": row.role,
        "description": row.description,
        "system_prompt": row.system_prompt,
        "tools": _load(row.tools, []),
        "status": row.status,
        "created_at": row.created_at.isoformat(),
    }


def create_agent(session: Session, *, key: str, name: str = "", role: str = "",
                 description: str = "", system_prompt: str = "",
                 tools: list[str] | None = None, status: str = "active") -> dict:
    require_role(session, "admin")
    context = require(session)
    key = (key or "").strip()
    if not KEY_RE.match(key):
        raise ValidationError("智能体标识需以小写字母开头，只含小写字母、数字、_ . -")
    if status not in AGENT_STATUSES:
        raise ValidationError("状态只能是 active 或 disabled")
    if not (name or key).strip():
        raise ValidationError("请填写名称")
    existing = session.scalars(
        select(Agent).where(Agent.tenant_id == context.tenant_id, Agent.key == key)
    ).first()
    if existing:
        raise Conflict("该标识已被占用")
    row = Agent(
        id=new_id("agt"),
        tenant_id=context.tenant_id,
        key=key,
        name=(name or key)[:120],
        role=str(role or "")[:120],
        description=str(description or ""),
        system_prompt=str(system_prompt or ""),
        tools=_dump(tools or []),
        status=status,
        created_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="agent.create", target=key,
              detail={"name": row.name, "status": status})
    return agent_row(row)


def list_agents(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(Agent).where(Agent.tenant_id == context.tenant_id).order_by(Agent.key)
    )
    return [agent_row(row) for row in rows]


def get_agent(session: Session, key: str) -> Agent:
    context = require(session)
    row = session.scalars(
        select(Agent).where(Agent.tenant_id == context.tenant_id, Agent.key == key)
    ).first()
    if not row:
        raise NotFound("智能体不存在")
    return row


# ---------------------------------------------------------------- 计划

def _levels(steps: list[dict]) -> list[list[dict]]:
    """按依赖分层；有环时报错。"""
    keys = [str(step["key"]) for step in steps]
    deps = {str(step["key"]): [str(item) for item in step.get("depends_on") or []] for step in steps}
    for step in steps:
        for dep in step.get("depends_on") or []:
            if str(dep) not in keys:
                raise ValidationError(f"步骤 {step['key']} 依赖了不存在的步骤 {dep}")
    remaining = set(keys)
    done: set[str] = set()
    levels: list[list[dict]] = []
    while remaining:
        ready = [
            step for step in steps
            if str(step["key"]) in remaining
            and all(dep in done for dep in deps[str(step["key"])])
        ]
        if not ready:
            raise ValidationError("计划存在循环依赖")
        levels.append(ready)
        for step in ready:
            remaining.discard(str(step["key"]))
            done.add(str(step["key"]))
    return levels


def create_plan(session: Session, *, goal: str, steps: list[dict]) -> dict:
    require_role(session, "member")
    context = require(session)
    goal = (goal or "").strip()
    if not goal:
        raise ValidationError("计划目标不能为空")
    if not steps:
        raise ValidationError("计划至少需要一个步骤")
    if len(steps) > MAX_STEPS:
        raise ValidationError(f"单个计划最多 {MAX_STEPS} 个步骤")
    keys: set[str] = set()
    normalized: list[dict] = []
    for raw in steps:
        key = str(raw.get("key") or "").strip()
        if not key:
            raise ValidationError("步骤缺少标识")
        if key in keys:
            raise ValidationError(f"步骤标识重复：{key}")
        keys.add(key)
        agent_key = str(raw.get("agent_key") or "").strip()
        agent = get_agent(session, agent_key)
        if agent.status != "active":
            raise ValidationError(f"智能体 {agent_key} 已停用")
        instruction = str(raw.get("instruction") or raw.get("title") or "").strip()
        if not instruction:
            raise ValidationError(f"步骤 {key} 缺少指令")
        normalized.append(
            {
                "key": key,
                "title": str(raw.get("title") or key)[:200],
                "agent_key": agent_key,
                "instruction": instruction,
                "depends_on": [str(item) for item in raw.get("depends_on") or []],
                "claims": raw.get("claims") or {},
            }
        )
    _levels(normalized)
    row = AgentPlan(
        id=new_id("apl"),
        tenant_id=context.tenant_id,
        goal=goal,
        steps=_dump(normalized),
        status="draft",
        created_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="agent.plan.create", target=row.id,
              detail={"goal": goal[:120], "steps": len(normalized)})
    return plan_row(row)


def plan_row(row: AgentPlan) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "goal": row.goal,
        "steps": _load(row.steps, []),
        "status": row.status,
        "summary": row.summary,
        "created_at": row.created_at.isoformat(),
    }


def list_plans(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(AgentPlan)
        .where(AgentPlan.tenant_id == context.tenant_id)
        .order_by(AgentPlan.created_at.desc())
    )
    return [plan_row(row) for row in rows]


def _plan(session: Session, plan_id: str) -> AgentPlan:
    row = session.get(AgentPlan, plan_id)
    if not row or row.tenant_id != require(session).tenant_id:
        raise NotFound("计划不存在")
    return row


# ---------------------------------------------------------------- 分派执行

def run_plan(session: Session, plan_id: str, *, input_text: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    plan = _plan(session, plan_id)
    if plan.status == "running":
        raise Conflict("该计划正在执行")
    steps = _load(plan.steps, [])
    levels = _levels(steps)
    run_id = new_id("arun")
    plan.run_id = run_id
    plan.status = "running"
    session.flush()

    # 先落分派记录，再并发执行；每个 worker 用独立会话更新自己那一行
    assignments: dict[str, AgentAssignment] = {}
    for group, level in enumerate(levels):
        for step in level:
            row = AgentAssignment(
                id=new_id("aas"),
                tenant_id=context.tenant_id,
                plan_id=plan.id,
                run_id=run_id,
                step_key=step["key"],
                title=step.get("title", step["key"]),
                agent_key=step["agent_key"],
                parallel_group=group,
                status="pending",
            )
            session.add(row)
            assignments[step["key"]] = row
    assignment_ids = {key: row.id for key, row in assignments.items()}
    session.commit()

    outputs: dict[str, str] = {}
    failures: dict[str, str] = {}
    tenant = TenantContext(tenant_id=context.tenant_id, user_id=context.user_id, role=context.role)

    for group, level in enumerate(levels):
        def worker(step: dict) -> dict:
            assignment_id = assignment_ids[step["key"]]
            upstream = "\n\n".join(
                f"【{dep}】{outputs.get(dep, '')}" for dep in step.get("depends_on") or []
            )
            with db.session_scope() as inner:
                with bound(inner, tenant):
                    row = inner.get(AgentAssignment, assignment_id)
                    agent = inner.scalars(
                        select(Agent).where(
                            Agent.tenant_id == context.tenant_id, Agent.key == step["agent_key"]
                        )
                    ).first()
                    if row is None or agent is None:
                        return {"key": step["key"], "status": "failed", "error": "分派或智能体丢失"}
                    row.status = "running"
                    started = _now()
                    inner.flush()
                    prompt = step["instruction"]
                    if agent.system_prompt:
                        prompt = f"{agent.system_prompt}\n\n{prompt}"
                    if upstream:
                        prompt = f"{prompt}\n\n【上游交接】\n{upstream}"
                    if input_text:
                        prompt = f"{prompt}\n\n【目标输入】\n{input_text}"
                    try:
                        result = agent_client.run_turn(
                            inner, prompt, agent_key=step["agent_key"], title=step["key"]
                        )
                        row.status = "succeeded"
                        row.output = result.reply
                    except Exception as exc:  # noqa: BLE001
                        row.status = "failed"
                        row.error = str(exc)[:600]
                    row.finished_at = _now()
                    row.duration_ms = max(
                        0, int((row.finished_at - started).total_seconds() * 1000)
                    )
                    inner.flush()
                    return {
                        "key": step["key"],
                        "status": row.status,
                        "output": row.output,
                        "error": row.error,
                    }

        with ThreadPoolExecutor(max_workers=max(1, min(4, len(level)))) as pool:
            results = [future.result() for future in [pool.submit(worker, step) for step in level]]
        for step, result in zip(level, results):
            if result["status"] == "succeeded":
                outputs[step["key"]] = result.get("output", "")
            else:
                failures[step["key"]] = result.get("error", "执行失败")

    # 分派行由 worker 的独立会话更新，主会话需要过期重读才能看到真实状态
    session.expire_all()

    # 共享消息：每个成功步骤向所有智能体交接产出
    for step in steps:
        if step["key"] not in outputs:
            continue
        seq = session.scalars(
            select(AgentMessage.seq)
            .where(AgentMessage.tenant_id == context.tenant_id, AgentMessage.run_id == run_id)
            .order_by(AgentMessage.seq.desc())
        ).first() or 0
        session.add(
            AgentMessage(
                id=new_id("amsg"),
                tenant_id=context.tenant_id,
                run_id=run_id,
                seq=seq + 1,
                sender=step["agent_key"],
                recipient="all",
                kind="handoff",
                content=outputs[step["key"]][:4000],
                refs=_dump([step["key"]]),
            )
        )

    # 冲突检测：同一主张出现不同取值
    claims: dict[str, dict[str, str]] = {}
    for step in steps:
        for topic, value in (step.get("claims") or {}).items():
            claims.setdefault(str(topic), {})[step["key"]] = str(value)
    for topic, per_step in claims.items():
        values = set(per_step.values())
        if len(values) > 1:
            session.add(
                AgentConflict(
                    id=new_id("acf"),
                    tenant_id=context.tenant_id,
                    run_id=run_id,
                    topic=topic,
                    positions=_dump(
                        [{"step": key, "agent": step_agent(steps, key), "claim": value}
                         for key, value in per_step.items()]
                    ),
                    status="open",
                )
            )

    plan.status = "failed" if failures else "completed"
    plan.summary = (
        f"完成 {len(outputs)} / {len(steps)} 个步骤"
        + (f"，失败：{', '.join(sorted(failures))}" if failures else "")
    )
    session.flush()
    audit.log(session, action="agent.assign", target=plan.id,
              detail={"run_id": run_id, "steps": len(steps), "groups": len(levels)})
    compute_metrics(session, run_id)
    return {
        "run_id": run_id,
        "plan_id": plan.id,
        "status": plan.status,
        "summary": plan.summary,
        "outputs": outputs,
        "failures": failures,
        "assignments": list_assignments(session, run_id=run_id),
    }


def step_agent(steps: list[dict], key: str) -> str:
    for step in steps:
        if step["key"] == key:
            return step["agent_key"]
    return ""


def list_assignments(session: Session, *, run_id: str = "", plan_id: str = "") -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(AgentAssignment).where(AgentAssignment.tenant_id == context.tenant_id)
    if run_id:
        stmt = stmt.where(AgentAssignment.run_id == run_id)
    if plan_id:
        stmt = stmt.where(AgentAssignment.plan_id == plan_id)
    rows = session.scalars(
        stmt.order_by(AgentAssignment.parallel_group, AgentAssignment.step_key)
    )
    return [
        {
            "id": row.id,
            "run_id": row.run_id,
            "step_key": row.step_key,
            "title": row.title,
            "agent_key": row.agent_key,
            "parallel_group": row.parallel_group,
            "status": row.status,
            "output": row.output,
            "error": row.error,
            "duration_ms": row.duration_ms,
        }
        for row in rows
    ]


# ---------------------------------------------------------------- 共享消息

def post_message(session: Session, run_id: str, *, sender: str, recipient: str = "all",
                 kind: str = "note", content: str = "", refs: list[str] | None = None) -> dict:
    require_role(session, "member")
    context = require(session)
    if not (content or "").strip():
        raise ValidationError("消息内容不能为空")
    get_agent(session, sender)
    if recipient not in {"all", "shared"}:
        get_agent(session, recipient)
    if kind not in {"note", "handoff", "tool_result", "question"}:
        raise ValidationError("消息类型只能是 note / handoff / tool_result / question")
    if not list_assignments(session, run_id=run_id):
        raise NotFound("该运行不存在或没有分派记录")
    seq = session.scalars(
        select(AgentMessage.seq)
        .where(AgentMessage.tenant_id == context.tenant_id, AgentMessage.run_id == run_id)
        .order_by(AgentMessage.seq.desc())
    ).first() or 0
    row = AgentMessage(
        id=new_id("amsg"),
        tenant_id=context.tenant_id,
        run_id=run_id,
        seq=seq + 1,
        sender=sender,
        recipient=recipient,
        kind=kind,
        content=content[:8000],
        refs=_dump(refs or []),
    )
    session.add(row)
    session.flush()
    audit.log(session, action="agent.message.post", target=run_id,
              detail={"sender": sender, "recipient": recipient, "kind": kind})
    return message_row(row)


def message_row(row: AgentMessage) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "seq": row.seq,
        "sender": row.sender,
        "recipient": row.recipient,
        "kind": row.kind,
        "content": row.content,
        "refs": _load(row.refs, []),
        "created_at": row.created_at.isoformat(),
    }


def list_messages(session: Session, run_id: str) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(AgentMessage)
        .where(AgentMessage.tenant_id == context.tenant_id, AgentMessage.run_id == run_id)
        .order_by(AgentMessage.seq)
    )
    return [message_row(row) for row in rows]


# ---------------------------------------------------------------- 工具校验

def _check_type(value, expected: str, path: str, issues: list[str]) -> None:
    if expected == "string" and not isinstance(value, str):
        issues.append(f"{path} 应为字符串")
    elif expected == "number" and not isinstance(value, (int, float)):
        issues.append(f"{path} 应为数字")
    elif expected == "integer" and not isinstance(value, int):
        issues.append(f"{path} 应为整数")
    elif expected == "boolean" and not isinstance(value, bool):
        issues.append(f"{path} 应为布尔值")
    elif expected == "array" and not isinstance(value, list):
        issues.append(f"{path} 应为数组")
    elif expected == "object" and not isinstance(value, dict):
        issues.append(f"{path} 应为对象")


def validate_output(schema: dict, output) -> list[str]:
    issues: list[str] = []
    if not schema:
        return issues
    _check_type(output, str(schema.get("type") or "object"), "$", issues)
    if isinstance(output, dict):
        for name in schema.get("required") or []:
            if name not in output:
                issues.append(f"缺少必填字段 {name}")
        for name, spec in (schema.get("properties") or {}).items():
            if name in output and isinstance(spec, dict):
                _check_type(output[name], str(spec.get("type") or "string"), name, issues)
    return issues


def validate_tool(session: Session, skill_key: str, *, output, schema: dict | None = None,
                  tool_call_id: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    skill = session.scalars(
        select(Skill).where(Skill.tenant_id == context.tenant_id, Skill.key == skill_key)
    ).first()
    if not skill:
        raise NotFound("工具不存在")
    effective = schema if schema is not None else _load(skill.input_schema, {})
    issues = validate_output(effective, output)
    row = ToolValidation(
        id=new_id("tval"),
        tenant_id=context.tenant_id,
        skill_key=skill_key,
        tool_call_id=tool_call_id,
        output=_dump(output)[:8000],
        valid=not issues,
        issues=_dump(issues),
        checked_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="tool.validate", target=skill_key,
              status="ok" if not issues else "invalid",
              detail={"valid": not issues, "issues": issues[:5]})
    return {"valid": not issues, "issues": issues, "skill_key": skill_key}


# ---------------------------------------------------------------- 冲突

def list_conflicts(session: Session, *, status: str = "") -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(AgentConflict).where(AgentConflict.tenant_id == context.tenant_id)
    if status:
        stmt = stmt.where(AgentConflict.status == status)
    rows = session.scalars(stmt.order_by(AgentConflict.created_at.desc()))
    return [
        {
            "id": row.id,
            "run_id": row.run_id,
            "topic": row.topic,
            "positions": _load(row.positions, []),
            "status": row.status,
            "resolution": row.resolution,
            "resolved_by": row.resolved_by,
            "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def create_conflict(session: Session, *, run_id: str, topic: str,
                    positions: list[dict]) -> dict:
    require_role(session, "member")
    context = require(session)
    topic = (topic or "").strip()
    if not topic:
        raise ValidationError("请填写冲突主题")
    if len(positions) < 2:
        raise ValidationError("冲突至少需要两方主张")
    if not list_assignments(session, run_id=run_id):
        raise NotFound("该运行不存在")
    row = AgentConflict(
        id=new_id("acf"),
        tenant_id=context.tenant_id,
        run_id=run_id,
        topic=topic[:120],
        positions=_dump(positions),
    )
    session.add(row)
    session.flush()
    audit.log(session, action="agent.conflict.detect", target=run_id, detail={"topic": topic})
    return {"id": row.id, "run_id": run_id, "topic": row.topic,
            "positions": positions, "status": row.status}


def resolve_conflict(session: Session, conflict_id: str, *, resolution: str) -> dict:
    require_role(session, "member")
    context = require(session)
    row = session.get(AgentConflict, conflict_id)
    if not row or row.tenant_id != context.tenant_id:
        raise NotFound("冲突不存在")
    if row.status == "resolved":
        raise Conflict("该冲突已经裁决")
    text = (resolution or "").strip()
    if not text:
        raise ValidationError("请填写裁决结论")
    row.status = "resolved"
    row.resolution = text[:2000]
    row.resolved_by = context.user_id or ""
    row.resolved_at = _now()
    session.flush()
    audit.log(session, action="agent.conflict.resolve", target=row.run_id,
              detail={"conflict_id": row.id, "topic": row.topic, "resolution": text[:200]})
    return {"id": row.id, "status": row.status, "resolution": row.resolution,
            "resolved_by": row.resolved_by}


# ---------------------------------------------------------------- 人工接管

def takeover(session: Session, run_id: str, *, action: str = "take", agent_key: str = "",
             reason: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    if action not in {"take", "release"}:
        raise ValidationError("动作只能是 take 或 release")
    if not list_assignments(session, run_id=run_id):
        raise NotFound("该运行不存在")
    row = session.scalars(
        select(AgentTakeover)
        .where(AgentTakeover.tenant_id == context.tenant_id, AgentTakeover.run_id == run_id)
        .order_by(AgentTakeover.created_at.desc())
    ).first()
    if action == "take":
        if row and row.status == "active":
            raise Conflict("该运行已在人工接管中")
        row = AgentTakeover(
            id=new_id("atk"),
            tenant_id=context.tenant_id,
            run_id=run_id,
            agent_key=str(agent_key or "")[:64],
            status="active",
            operator=context.user_id or "",
            reason=str(reason or "")[:600],
            taken_at=_now(),
        )
        session.add(row)
    else:
        if not row or row.status != "active":
            raise Conflict("该运行没有进行中的接管")
        row.status = "released"
        row.released_at = _now()
    session.flush()
    audit.log(session, action="agent.takeover", target=run_id,
              detail={"action": action, "agent": row.agent_key, "operator": row.operator})
    return {
        "run_id": row.run_id,
        "agent_key": row.agent_key,
        "status": row.status,
        "operator": row.operator,
        "reason": row.reason,
        "taken_at": row.taken_at.isoformat() if row.taken_at else None,
        "released_at": row.released_at.isoformat() if row.released_at else None,
    }


# ---------------------------------------------------------------- 指标

def compute_metrics(session: Session, run_id: str) -> list[AgentMetric]:
    context = require(session)
    assignments = list(
        session.scalars(
            select(AgentAssignment).where(
                AgentAssignment.tenant_id == context.tenant_id,
                AgentAssignment.run_id == run_id,
            )
        )
    )
    messages = list(
        session.scalars(
            select(AgentMessage).where(
                AgentMessage.tenant_id == context.tenant_id,
                AgentMessage.run_id == run_id,
            )
        )
    )
    conflicts = list(
        session.scalars(
            select(AgentConflict).where(
                AgentConflict.tenant_id == context.tenant_id,
                AgentConflict.run_id == run_id,
            )
        )
    )
    per_agent: dict[str, dict] = {}
    for row in assignments:
        bucket = per_agent.setdefault(
            row.agent_key,
            {"tasks": 0, "succeeded": 0, "failed": 0, "duration": 0, "handoffs": 0},
        )
        bucket["tasks"] += 1
        if row.status == "succeeded":
            bucket["succeeded"] += 1
        elif row.status == "failed":
            bucket["failed"] += 1
        bucket["duration"] += row.duration_ms
    for row in messages:
        if row.kind == "handoff" and row.sender in per_agent:
            per_agent[row.sender]["handoffs"] += 1
    for row in conflicts:
        for position in _load(row.positions, []):
            agent = str(position.get("agent") or "")
            if agent in per_agent:
                per_agent[agent]["conflicts"] = per_agent[agent].get("conflicts", 0) + 1

    # 重新计算时先清掉旧指标，避免重复累加
    for old in session.scalars(
        select(AgentMetric).where(
            AgentMetric.tenant_id == context.tenant_id, AgentMetric.run_id == run_id
        )
    ):
        session.delete(old)
    session.flush()
    created: list[AgentMetric] = []
    for agent_key, bucket in per_agent.items():
        row = AgentMetric(
            id=new_id("amet"),
            tenant_id=context.tenant_id,
            run_id=run_id,
            agent_key=agent_key,
            tasks=bucket["tasks"],
            succeeded=bucket["succeeded"],
            failed=bucket["failed"],
            handoffs=bucket["handoffs"],
            conflicts=bucket.get("conflicts", 0),
            avg_duration_ms=round(bucket["duration"] / max(1, bucket["tasks"]), 1),
        )
        session.add(row)
        created.append(row)
    session.flush()
    return created


def view_metrics(session: Session, run_id: str) -> dict:
    require_role(session, "member")
    context = require(session)
    if not list_assignments(session, run_id=run_id):
        raise NotFound("该运行不存在")
    rows = list(
        session.scalars(
            select(AgentMetric).where(
                AgentMetric.tenant_id == context.tenant_id, AgentMetric.run_id == run_id
            )
        )
    )
    if not rows:
        rows = compute_metrics(session, run_id)
    audit.log(session, action="agent.metrics.view", target=run_id,
              detail={"agents": len(rows)})
    return {
        "run_id": run_id,
        "agents": [
            {
                "agent_key": row.agent_key,
                "tasks": row.tasks,
                "succeeded": row.succeeded,
                "failed": row.failed,
                "handoffs": row.handoffs,
                "conflicts": row.conflicts,
                "avg_duration_ms": row.avg_duration_ms,
                "success_rate": round(row.succeeded / row.tasks, 3) if row.tasks else 0,
            }
            for row in rows
        ],
    }
