"""流程编排能力域服务（FR-WF-001..012）。

在既有 sequential / parallel / supervisor 之上增加「图」执行：
节点有类型，连线可带条件，人工任务会真正挂起等待决定，版本与发布决定跑哪一版。

边界：
- 条件表达式不使用 `eval`，只支持白名单语法（比较、contains、notempty），
  无法解析时明确 422，不猜语义。
- 人工任务未决定前流程停在 waiting_human，不做「超时自动通过」。
- 延时节点到点需要一次 resume（或调度触发），不假装时间已经过去。
- 并行节点的分支按顺序执行并逐条留痕；真正的并发分派在 MA 能力域实现，
  这里不宣称并发。
"""

from __future__ import annotations

import json
import re
import hashlib
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.flow import (
    HumanTask,
    HumanTaskSignoff,
    TaskReminder,
    WorkflowCompensation,
    WorkflowGraph,
    WorkflowNodeDef,
    WorkflowRelease,
    WorkflowRole,
    WorkflowRunState,
    WorkflowTrace,
    WorkflowVariable,
    WorkflowVersion,
)
from app.models.orchestration import Workflow, WorkflowNodeRun, WorkflowRun
from app.services import agent_client, audit

NODE_KINDS: dict[str, dict] = {
    "start": {"label": "起点", "category": "control", "schema": {}},
    "end": {"label": "终点", "category": "control", "schema": {}},
    "agent": {
        "label": "智能体",
        "category": "action",
        "schema": {"instruction": "要它做什么", "agent_key": "使用哪个 Agent"},
    },
    "tool": {
        "label": "工具",
        "category": "action",
        "schema": {"instruction": "工具调用说明", "tool_key": "工具标识"},
    },
    "condition": {
        "label": "条件分支",
        "category": "control",
        "schema": {"expression": "例如 {{amount}} > 10000"},
    },
    "human": {
        "label": "人工任务",
        "category": "human",
        "schema": {"title": "任务标题", "assignees": "处理人列表", "mode": "any / all / sequential"},
    },
    "subflow": {
        "label": "子流程",
        "category": "action",
        "schema": {"workflow_id": "要调用的流程"},
    },
    "delay": {"label": "延时", "category": "control", "schema": {"seconds": "等待秒数"}},
    "notify": {
        "label": "通知",
        "category": "action",
        "schema": {"channel": "inbox / webhook", "message": "通知内容"},
    },
    "parallel": {"label": "并行分组", "category": "control", "schema": {}},
    "join": {"label": "汇聚", "category": "control", "schema": {}},
}

PRIORITY = ("any", "all", "sequential")
ROLE_CAPS = {"designer": "design", "operator": "run", "approver": "approve"}
CONFLICTS = {("designer", "approver"), ("operator", "approver")}
VARIABLE_TYPES = {"string", "number", "boolean", "json"}
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=None) if value.tzinfo else value


def _load(text: str | None, default):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return default


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _workflow(session: Session, workflow_id: str) -> Workflow:
    row = session.get(Workflow, workflow_id)
    if not row or row.tenant_id != require(session).tenant_id:
        raise NotFound("流程不存在")
    return row


# ---------------------------------------------------------------- 节点类型

def seed_node_defs(session: Session) -> None:
    context = require(session)
    existing = {
        row.kind
        for row in session.scalars(
            select(WorkflowNodeDef).where(WorkflowNodeDef.tenant_id == context.tenant_id)
        )
    }
    for kind, meta in NODE_KINDS.items():
        if kind in existing:
            continue
        session.add(
            WorkflowNodeDef(
                id=new_id("wnd"),
                tenant_id=context.tenant_id,
                kind=kind,
                label=meta["label"],
                category=meta["category"],
                config_schema=_dump(meta["schema"]),
                builtin=True,
            )
        )
    session.flush()


def list_node_defs(session: Session) -> list[dict]:
    seed_node_defs(session)
    context = require(session)
    rows = session.scalars(
        select(WorkflowNodeDef)
        .where(WorkflowNodeDef.tenant_id == context.tenant_id)
        .order_by(WorkflowNodeDef.builtin.desc(), WorkflowNodeDef.kind)
    )
    return [
        {
            "kind": row.kind,
            "label": row.label,
            "category": row.category,
            "config_schema": _load(row.config_schema, {}),
            "builtin": row.builtin,
        }
        for row in rows
    ]


def register_node_def(session: Session, *, kind: str, label: str, category: str = "action",
                      config_schema: dict | None = None) -> dict:
    require_role(session, "admin")
    context = require(session)
    kind = (kind or "").strip()
    if not NAME_RE.match(kind.replace("-", "_")):
        raise ValidationError("节点类型标识只能是字母、数字与下划线")
    if kind in NODE_KINDS:
        raise Conflict("内置节点类型不可覆盖")
    row = session.scalars(
        select(WorkflowNodeDef).where(
            WorkflowNodeDef.tenant_id == context.tenant_id, WorkflowNodeDef.kind == kind
        )
    ).first()
    if row:
        row.label = label or row.label
        row.category = category or row.category
        row.config_schema = _dump(config_schema or {})
    else:
        row = WorkflowNodeDef(
            id=new_id("wnd"),
            tenant_id=context.tenant_id,
            kind=kind,
            label=label or kind,
            category=category or "action",
            config_schema=_dump(config_schema or {}),
            builtin=False,
        )
        session.add(row)
    session.flush()
    audit.log(session, action="workflow.node.define", target=kind, detail={"label": label})
    return {
        "kind": row.kind,
        "label": row.label,
        "category": row.category,
        "config_schema": _load(row.config_schema, {}),
        "builtin": row.builtin,
    }


# ---------------------------------------------------------------- 图与校验

def _graph_row(session: Session, workflow_id: str) -> WorkflowGraph | None:
    context = require(session)
    return session.scalars(
        select(WorkflowGraph).where(
            WorkflowGraph.tenant_id == context.tenant_id, WorkflowGraph.workflow_id == workflow_id
        )
    ).first()


def _validate_config(node: dict) -> None:
    kind = node["kind"]
    config = node.get("config") or {}
    if kind == "agent" and not str(config.get("instruction") or "").strip():
        raise ValidationError(f"节点 {node['key']} 缺少指令")
    if kind == "condition" and not str(config.get("expression") or "").strip():
        raise ValidationError(f"节点 {node['key']} 缺少条件表达式")
    if kind == "human":
        if not str(config.get("title") or "").strip():
            raise ValidationError(f"节点 {node['key']} 缺少任务标题")
        if not (config.get("assignees") or []):
            raise ValidationError(f"节点 {node['key']} 至少需要一个处理人")
        if str(config.get("mode") or "any") not in PRIORITY:
            raise ValidationError(f"节点 {node['key']} 的会签方式只能是 {'/'.join(PRIORITY)}")
    if kind == "delay":
        try:
            seconds = int(config.get("seconds", 0))
        except (TypeError, ValueError):
            raise ValidationError(f"节点 {node['key']} 的延时必须是整数秒") from None
        if seconds < 0:
            raise ValidationError(f"节点 {node['key']} 的延时不能为负")
    if kind == "notify" and not str(config.get("message") or "").strip():
        raise ValidationError(f"节点 {node['key']} 缺少通知内容")
    if kind == "subflow" and not str(config.get("workflow_id") or "").strip():
        raise ValidationError(f"节点 {node['key']} 缺少子流程标识")


def validate_graph(session: Session, nodes: list[dict], edges: list[dict]) -> None:
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValidationError("图必须是节点与连线的数组")
    if not nodes:
        raise ValidationError("图至少需要一个节点")
    keys: set[str] = set()
    for node in nodes:
        key = str(node.get("key") or "").strip()
        if not key:
            raise ValidationError("节点缺少标识")
        if key in keys:
            raise ValidationError(f"节点标识重复：{key}")
        keys.add(key)
        kind = str(node.get("kind") or "").strip()
        if kind not in NODE_KINDS:
            raise ValidationError(f"未知节点类型：{kind}")
        _validate_config({**node, "key": key, "kind": kind})
    if not any(node.get("kind") == "start" for node in nodes):
        raise ValidationError("图必须有一个起点节点")
    if not any(node.get("kind") == "end" for node in nodes):
        raise ValidationError("图必须有一个终点节点")

    seen: set[tuple[str, str]] = set()
    for edge in edges:
        source = str(edge.get("from") or "").strip()
        target = str(edge.get("to") or "").strip()
        if source not in keys or target not in keys:
            raise ValidationError(f"连线指向不存在的节点：{source} → {target}")
        if source == target:
            raise ValidationError(f"节点不能连接自己：{source}")
        if (source, target) in seen:
            raise ValidationError(f"重复连线：{source} → {target}")
        seen.add((source, target))

    # 环检测：流程必须是 DAG，否则执行时可能无限循环
    indegree = {key: 0 for key in keys}
    adjacency: dict[str, list[str]] = {key: [] for key in keys}
    for source, target in seen:
        adjacency[source].append(target)
        indegree[target] += 1
    queue = [key for key, value in indegree.items() if value == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited != len(keys):
        raise ValidationError("流程存在环，请改成有向无环图")


def save_graph(session: Session, workflow_id: str, *, nodes: list[dict], edges: list[dict]) -> dict:
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "design")
    validate_graph(session, nodes, edges)
    context = require(session)
    row = _graph_row(session, workflow_id)
    if row is None:
        row = WorkflowGraph(
            id=new_id("wgr"),
            tenant_id=context.tenant_id,
            workflow_id=workflow_id,
            nodes="[]",
            edges="[]",
            revision=0,
        )
        session.add(row)
    row.nodes = _dump(nodes)
    row.edges = _dump(edges)
    row.revision += 1
    row.updated_by = context.user_id or ""
    # 画布与旧定义保持同步：图存在时以图为准，旧字段只留节点数量用于列表展示
    workflow.definition = _dump(
        [
            {
                "key": node["key"],
                "agent_key": (node.get("config") or {}).get("agent_key", "default"),
                "instruction": (node.get("config") or {}).get("instruction", ""),
            }
            for node in nodes
            if node.get("kind") in {"agent", "tool"}
        ]
    )
    session.flush()
    audit.log(
        session,
        action="workflow.graph.save",
        target=workflow_id,
        detail={"revision": row.revision, "nodes": len(nodes), "edges": len(edges)},
    )
    return graph_row(row)


def graph_row(row: WorkflowGraph) -> dict:
    return {
        "workflow_id": row.workflow_id,
        "nodes": _load(row.nodes, []),
        "edges": _load(row.edges, []),
        "revision": row.revision,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def get_graph(session: Session, workflow_id: str) -> dict:
    _workflow(session, workflow_id)
    row = _graph_row(session, workflow_id)
    if row is None:
        return {"workflow_id": workflow_id, "nodes": [], "edges": [], "revision": 0,
                "updated_by": "", "updated_at": None}
    return graph_row(row)


# ---------------------------------------------------------------- 版本

def create_version(session: Session, workflow_id: str, *, note: str = "") -> dict:
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "design")
    context = require(session)
    graph = _graph_row(session, workflow_id)
    if graph is None:
        raise ValidationError("请先保存画布再建版本")
    last = session.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.tenant_id == context.tenant_id,
               WorkflowVersion.workflow_id == workflow_id)
        .order_by(WorkflowVersion.version.desc())
    ).first()
    version = (last.version if last else 0) + 1
    row = WorkflowVersion(
        id=new_id("wver"),
        tenant_id=context.tenant_id,
        workflow_id=workflow_id,
        version=version,
        status="draft",
        definition=_dump({"nodes": _load(graph.nodes, []), "edges": _load(graph.edges, [])}),
        note=str(note or "")[:300],
        created_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="workflow.version.create", target=workflow_id,
              detail={"version_id": row.id, "version": version})
    return version_row(row)


def version_row(row: WorkflowVersion) -> dict:
    definition = _load(row.definition, {})
    return {
        "id": row.id,
        "workflow_id": row.workflow_id,
        "version": row.version,
        "status": row.status,
        "note": row.note,
        "node_count": len(definition.get("nodes") or []),
        "edge_count": len(definition.get("edges") or []),
        "created_at": row.created_at.isoformat(),
        "published_at": row.published_at.isoformat() if row.published_at else None,
    }


def list_versions(session: Session, workflow_id: str) -> list[dict]:
    _workflow(session, workflow_id)
    context = require(session)
    rows = session.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.tenant_id == context.tenant_id,
               WorkflowVersion.workflow_id == workflow_id)
        .order_by(WorkflowVersion.version.desc())
    )
    return [version_row(row) for row in rows]


def active_version(session: Session, workflow_id: str) -> WorkflowVersion | None:
    context = require(session)
    release = session.scalars(
        select(WorkflowRelease)
        .where(WorkflowRelease.tenant_id == context.tenant_id,
               WorkflowRelease.workflow_id == workflow_id,
               WorkflowRelease.status == "active")
        .order_by(WorkflowRelease.created_at.desc())
    ).first()
    if release:
        return session.get(WorkflowVersion, release.version_id)
    return None


def resolve_graph(session: Session, workflow_id: str) -> tuple[dict | None, str]:
    version = active_version(session, workflow_id)
    if version:
        definition = _load(version.definition, {})
        if definition.get("nodes"):
            return definition, version.id
    graph = _graph_row(session, workflow_id)
    if graph and _load(graph.nodes, []):
        return {"nodes": _load(graph.nodes, []), "edges": _load(graph.edges, [])}, ""
    return None, ""


def _version_graph(session: Session, version_id: str) -> dict | None:
    if not version_id:
        return None
    row = session.get(WorkflowVersion, version_id)
    # 调用方虽然都从「已按租户过滤的发布/状态」拿 version_id，这里仍显式校验一次：
    # 这个函数接受的是裸 id，将来多一个调用点就可能变成越权读取别人的流程图。
    if not row or row.tenant_id != require(session).tenant_id:
        return None
    definition = _load(row.definition, {})
    return definition if definition.get("nodes") else None


def select_graph_for_new_run(session: Session, workflow_id: str) -> tuple[dict | None, str]:
    """为新运行选版本：灰度按比例分桶，同一流程的运行次数决定落在哪一版。"""
    context = require(session)
    release = session.scalars(
        select(WorkflowRelease)
        .where(WorkflowRelease.tenant_id == context.tenant_id,
               WorkflowRelease.workflow_id == workflow_id,
               WorkflowRelease.status == "active")
        .order_by(WorkflowRelease.created_at.desc())
    ).first()
    if not release:
        return resolve_graph(session, workflow_id)
    active_graph = _version_graph(session, release.version_id)
    if not active_graph:
        return resolve_graph(session, workflow_id)
    if release.strategy == "percentage" and release.percent < 100:
        run_count = len(
            list(
                session.scalars(
                    select(WorkflowRun.id).where(
                        WorkflowRun.tenant_id == context.tenant_id,
                        WorkflowRun.workflow_id == workflow_id,
                    )
                )
            )
        )
        seed = f"{context.tenant_id}:{workflow_id}:{run_count}".encode()
        bucket = int(hashlib.sha256(seed).hexdigest()[:8], 16) % 100
        if bucket >= release.percent:
            previous = session.scalars(
                select(WorkflowRelease)
                .where(WorkflowRelease.tenant_id == context.tenant_id,
                       WorkflowRelease.workflow_id == workflow_id,
                       WorkflowRelease.status == "superseded")
                .order_by(WorkflowRelease.created_at.desc())
            ).first()
            old_graph = _version_graph(session, previous.version_id) if previous else None
            if old_graph:
                return old_graph, previous.version_id
    return active_graph, release.version_id


# ---------------------------------------------------------------- 变量

def list_variables(session: Session, workflow_id: str) -> list[dict]:
    _workflow(session, workflow_id)
    context = require(session)
    rows = session.scalars(
        select(WorkflowVariable)
        .where(WorkflowVariable.tenant_id == context.tenant_id,
               WorkflowVariable.workflow_id == workflow_id)
        .order_by(WorkflowVariable.name)
    )
    return [variable_row(row) for row in rows]


def variable_row(row: WorkflowVariable) -> dict:
    value = row.default_value
    if row.sensitive and value:
        value = "******"
    return {
        "name": row.name,
        "type": row.type,
        "default_value": value,
        "scope": row.scope,
        "sensitive": row.sensitive,
    }


def upsert_variable(session: Session, workflow_id: str, *, name: str, type: str = "string",
                    default_value: str = "", scope: str = "run", sensitive: bool = False) -> dict:
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "design")
    context = require(session)
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise ValidationError("变量名只能是字母、数字与下划线，且不以数字开头")
    if type not in VARIABLE_TYPES:
        raise ValidationError(f"变量类型只能是 {'/'.join(sorted(VARIABLE_TYPES))}")
    if scope not in {"run", "workflow"}:
        raise ValidationError("变量作用域只能是 run 或 workflow")
    row = session.scalars(
        select(WorkflowVariable).where(
            WorkflowVariable.tenant_id == context.tenant_id,
            WorkflowVariable.workflow_id == workflow_id,
            WorkflowVariable.name == name,
        )
    ).first()
    if row is None:
        row = WorkflowVariable(
            id=new_id("wvar"),
            tenant_id=context.tenant_id,
            workflow_id=workflow_id,
            name=name,
        )
        session.add(row)
    row.type = type
    row.default_value = str(default_value or "")
    row.scope = scope
    row.sensitive = bool(sensitive)
    session.flush()
    audit.log(session, action="workflow.variable.update", target=workflow_id,
              detail={"name": name, "type": type})
    return variable_row(row)


# ---------------------------------------------------------------- 角色

def _require_capability(session: Session, workflow_id: str, capability: str) -> None:
    context = require(session)
    rows = list(
        session.scalars(
            select(WorkflowRole).where(
                WorkflowRole.tenant_id == context.tenant_id,
                WorkflowRole.workflow_id == workflow_id,
            )
        )
    )
    if not rows:
        # 未分配角色时沿用既有租户角色语义
        require_role(session, "member")
        return
    allowed = {
        row.user_id
        for row in rows
        if capability in _load(row.permissions, []) or ROLE_CAPS.get(row.role) == capability
    }
    if context.user_id not in allowed and context.role not in {"owner"}:
        raise ValidationError("当前账号没有该流程的此项权限")


def list_roles(session: Session, workflow_id: str) -> list[dict]:
    _workflow(session, workflow_id)
    context = require(session)
    rows = session.scalars(
        select(WorkflowRole).where(WorkflowRole.tenant_id == context.tenant_id,
                                   WorkflowRole.workflow_id == workflow_id)
    )
    return [
        {"role": row.role, "user_id": row.user_id, "permissions": _load(row.permissions, [])}
        for row in rows
    ]


def assign_role(session: Session, workflow_id: str, *, role: str, user_id: str,
                permissions: list[str] | None = None) -> dict:
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "design")
    context = require(session)
    if role not in ROLE_CAPS:
        raise ValidationError(f"角色只能是 {'/'.join(ROLE_CAPS)}")
    user_id = (user_id or "").strip()
    if not user_id:
        raise ValidationError("请指定用户")
    others = {
        row.role
        for row in session.scalars(
            select(WorkflowRole).where(
                WorkflowRole.tenant_id == context.tenant_id,
                WorkflowRole.workflow_id == workflow_id,
                WorkflowRole.user_id == user_id,
            )
        )
    }
    for left, right in CONFLICTS:
        if (role == left and right in others) or (role == right and left in others):
            raise ValidationError("职责分离：同一人不能同时承担设计与审批（或运行与审批）")
    row = session.scalars(
        select(WorkflowRole).where(
            WorkflowRole.tenant_id == context.tenant_id,
            WorkflowRole.workflow_id == workflow_id,
            WorkflowRole.role == role,
            WorkflowRole.user_id == user_id,
        )
    ).first()
    if row is None:
        row = WorkflowRole(
            id=new_id("wrole"),
            tenant_id=context.tenant_id,
            workflow_id=workflow_id,
            role=role,
            user_id=user_id,
        )
        session.add(row)
    row.permissions = _dump(permissions or [ROLE_CAPS[role]])
    session.flush()
    audit.log(session, action="workflow.role.assign", target=workflow_id,
              detail={"role": role, "user_id": user_id})
    return {"role": role, "user_id": user_id, "permissions": _load(row.permissions, [])}


# ---------------------------------------------------------------- 发布与回滚

def create_release(session: Session, workflow_id: str, *, version_id: str = "",
                   strategy: str = "all", percent: int = 100, note: str = "") -> dict:
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "design")
    context = require(session)
    if strategy not in {"all", "percentage"}:
        raise ValidationError("发布策略只能是 all 或 percentage")
    if strategy == "percentage":
        if not 1 <= int(percent) <= 100:
            raise ValidationError("灰度比例必须在 1 到 100 之间")
    else:
        percent = 100
    if version_id:
        row = session.get(WorkflowVersion, version_id)
        if not row or row.tenant_id != context.tenant_id or row.workflow_id != workflow_id:
            raise NotFound("版本不存在")
    else:
        row = session.scalars(
            select(WorkflowVersion)
            .where(WorkflowVersion.tenant_id == context.tenant_id,
                   WorkflowVersion.workflow_id == workflow_id)
            .order_by(WorkflowVersion.version.desc())
        ).first()
        if not row:
            raise ValidationError("先创建一个版本再发布")
    for previous in session.scalars(
        select(WorkflowRelease).where(
            WorkflowRelease.tenant_id == context.tenant_id,
            WorkflowRelease.workflow_id == workflow_id,
            WorkflowRelease.status == "active",
        )
    ):
        previous.status = "superseded"
    row.status = "published"
    row.published_at = _now()
    release = WorkflowRelease(
        id=new_id("wrel"),
        tenant_id=context.tenant_id,
        workflow_id=workflow_id,
        version_id=row.id,
        strategy=strategy,
        percent=percent,
        status="active",
        note=str(note or "")[:300],
        created_by=context.user_id or "",
    )
    session.add(release)
    session.flush()
    audit.log(session, action="workflow.release", target=workflow_id,
              detail={"release_id": release.id, "version": row.version,
                      "strategy": strategy, "percent": percent})
    return release_row(release, row)


def release_row(release: WorkflowRelease, version: WorkflowVersion | None = None) -> dict:
    return {
        "id": release.id,
        "workflow_id": release.workflow_id,
        "version_id": release.version_id,
        "version": version.version if version else None,
        "strategy": release.strategy,
        "percent": release.percent,
        "status": release.status,
        "note": release.note,
        "created_at": release.created_at.isoformat(),
        "rolled_back_at": release.rolled_back_at.isoformat() if release.rolled_back_at else None,
    }


def list_releases(session: Session, workflow_id: str) -> list[dict]:
    _workflow(session, workflow_id)
    context = require(session)
    rows = session.scalars(
        select(WorkflowRelease)
        .where(WorkflowRelease.tenant_id == context.tenant_id,
               WorkflowRelease.workflow_id == workflow_id)
        .order_by(WorkflowRelease.created_at.desc())
    )
    return [release_row(row, session.get(WorkflowVersion, row.version_id)) for row in rows]


def rollback(session: Session, workflow_id: str, *, release_id: str = "") -> dict:
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "design")
    context = require(session)
    if release_id:
        active = session.get(WorkflowRelease, release_id)
        if not active or active.tenant_id != context.tenant_id or active.workflow_id != workflow_id:
            raise NotFound("发布记录不存在")
    else:
        active = session.scalars(
            select(WorkflowRelease)
            .where(WorkflowRelease.tenant_id == context.tenant_id,
                   WorkflowRelease.workflow_id == workflow_id,
                   WorkflowRelease.status == "active")
            .order_by(WorkflowRelease.created_at.desc())
        ).first()
    if not active:
        raise Conflict("没有可回滚的发布")
    previous = session.scalars(
        select(WorkflowRelease)
        .where(WorkflowRelease.tenant_id == context.tenant_id,
               WorkflowRelease.workflow_id == workflow_id,
               WorkflowRelease.status == "superseded",
               WorkflowRelease.created_at < active.created_at)
        .order_by(WorkflowRelease.created_at.desc())
    ).first()
    active.status = "rolled_back"
    active.rolled_back_at = _now()
    if previous:
        previous.status = "active"
    session.flush()
    audit.log(session, action="workflow.rollback", target=workflow_id,
              detail={"from": active.id, "to": previous.id if previous else ""})
    return {
        "rolled_back": release_row(active, session.get(WorkflowVersion, active.version_id)),
        "active": release_row(previous, session.get(WorkflowVersion, previous.version_id)) if previous else None,
    }


# ---------------------------------------------------------------- 条件与模板

def render_template(text: str, variables: dict) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        value = variables.get(name, "")
        if isinstance(value, (dict, list)):
            return _dump(value)
        if isinstance(value, bool):
            return "true" if value else "false"
        return "" if value is None else str(value)

    return VAR_RE.sub(replace, str(text or ""))


def _coerce(raw: str, reference):
    raw = raw.strip()
    if (raw.startswith("'") and raw.endswith("'")) or (raw.startswith('"') and raw.endswith('"')):
        return raw[1:-1]
    if raw in {"true", "false"}:
        return raw == "true"
    if isinstance(reference, (int, float)) or re.fullmatch(r"-?\d+(\.\d+)?", raw):
        try:
            return float(raw)
        except ValueError:
            return raw
    return raw


def evaluate_condition(expression: str, variables: dict) -> bool:
    text = str(expression or "").strip()
    if not text:
        raise ValidationError("条件表达式为空")
    if text in {"true", "false"}:
        return text == "true"
    call = re.fullmatch(
        r"(contains|notempty)\(\s*\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}\s*(?:,\s*(.+?))?\s*\)",
        text,
    )
    if call:
        func, name, arg = call.group(1), call.group(2), call.group(3)
        value = variables.get(name)
        if func == "notempty":
            return bool(str(value or "").strip())
        return str(_coerce(arg or "", value)) in str(value or "")
    compare = re.fullmatch(
        r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}\s*(==|!=|>=|<=|>|<)\s*(.+)",
        text,
    )
    if compare:
        name, operator, raw = compare.group(1), compare.group(2), compare.group(3)
        left = variables.get(name, "")
        right = _coerce(raw, left)
        if operator in {">", "<", ">=", "<="}:
            try:
                left_num, right_num = float(left), float(right)
            except (TypeError, ValueError):
                raise ValidationError(f"条件 {text} 需要数值比较") from None
            return {
                ">": left_num > right_num,
                "<": left_num < right_num,
                ">=": left_num >= right_num,
                "<=": left_num <= right_num,
            }[operator]
        equal = str(left) == str(right) if operator == "==" else str(left) != str(right)
        return equal
    raise ValidationError(f"无法解析的条件表达式：{text}")


# ---------------------------------------------------------------- 运行

def _trace(session: Session, *, run_id: str, node_key: str, event: str, status: str,
           input_text: str = "", output_text: str = "", started: datetime | None = None,
           finished: datetime | None = None) -> None:
    context = require(session)
    seq = session.scalars(
        select(WorkflowTrace.seq)
        .where(WorkflowTrace.tenant_id == context.tenant_id, WorkflowTrace.run_id == run_id)
        .order_by(WorkflowTrace.seq.desc())
    ).first() or 0
    duration = 0
    if started and finished:
        duration = max(0, int((_naive(finished) - _naive(started)).total_seconds() * 1000))
    session.add(
        WorkflowTrace(
            id=new_id("wtr"),
            tenant_id=context.tenant_id,
            run_id=run_id,
            node_key=node_key,
            seq=seq + 1,
            event=event,
            status=status,
            input_excerpt=str(input_text or "")[:800],
            output_excerpt=str(output_text or "")[:800],
            started_at=started,
            finished_at=finished,
            duration_ms=duration,
        )
    )
    session.flush()


def _state(session: Session, run_id: str) -> WorkflowRunState:
    context = require(session)
    row = session.scalars(
        select(WorkflowRunState).where(
            WorkflowRunState.tenant_id == context.tenant_id, WorkflowRunState.run_id == run_id
        )
    ).first()
    if not row:
        raise NotFound("运行状态不存在")
    return row


def _outgoing(graph: dict, key: str) -> list[dict]:
    return [edge for edge in graph.get("edges") or [] if edge.get("from") == key]


def _next_edge(graph: dict, key: str, variables: dict) -> str:
    edges = _outgoing(graph, key)
    if not edges:
        return ""
    conditional = [edge for edge in edges if str(edge.get("condition") or "").strip()]
    if conditional:
        for edge in conditional:
            if evaluate_condition(str(edge["condition"]), variables):
                return str(edge["to"])
        fallback = [edge for edge in edges if not str(edge.get("condition") or "").strip()]
        return str(fallback[0]["to"]) if fallback else ""
    return str(edges[0]["to"])


def start_run(session: Session, workflow_id: str, input_text: str = "") -> dict | None:
    """按图执行；没有图时返回 None，由调用方回落到既有拓扑实现。"""
    require_role(session, "member")
    workflow = _workflow(session, workflow_id)
    _require_capability(session, workflow.id, "run")
    graph, version_id = select_graph_for_new_run(session, workflow_id)
    if not graph:
        return None
    context = require(session)
    variables: dict = {}
    for row in session.scalars(
        select(WorkflowVariable).where(
            WorkflowVariable.tenant_id == context.tenant_id,
            WorkflowVariable.workflow_id == workflow_id,
        )
    ):
        if row.sensitive:
            continue
        variables[row.name] = _typed(row.type, row.default_value)
    variables["input"] = input_text

    run = WorkflowRun(
        id=new_id("wrun"),
        tenant_id=context.tenant_id,
        workflow_id=workflow.id,
        status="running",
        input_text=str(input_text or ""),
        artifacts="[]",
    )
    session.add(run)
    state = WorkflowRunState(
        id=new_id("wrst"),
        tenant_id=context.tenant_id,
        run_id=run.id,
        workflow_id=workflow.id,
        status="running",
        version_id=version_id,
        variables=_dump(variables),
    )
    session.add(state)
    session.flush()
    audit.log(session, action="workflow.run", target=workflow.id,
              detail={"run_id": run.id, "version_id": version_id, "mode": "graph"})

    start = next((node for node in graph["nodes"] if node.get("kind") == "start"), None)
    if not start:
        return _fail(session, workflow, run, state, "图缺少起点节点")
    return _advance(session, workflow, graph, run, state, start["key"], str(input_text or ""),
                    variables, depth=0)


def _typed(kind: str, raw: str):
    if kind == "number":
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 0
    if kind == "boolean":
        return str(raw).lower() in {"1", "true", "yes"}
    if kind == "json":
        return _load(raw, {})
    return raw


def _fail(session: Session, workflow: Workflow, run: WorkflowRun, state: WorkflowRunState,
          reason: str) -> dict:
    run.status = "failed"
    run.error = str(reason)[:600]
    run.finished_at = _now()
    state.status = "failed"
    state.reason = str(reason)[:600]
    session.flush()
    audit.log(session, action="workflow.finish", target=workflow.id, status="failed",
              detail={"run_id": run.id, "reason": str(reason)[:200]})
    return run_row(run, _load(run.artifacts, []), state)


def _finish(session: Session, workflow: Workflow, run: WorkflowRun, state: WorkflowRunState,
            artifacts: list[dict]) -> dict:
    run.status = "succeeded"
    run.artifacts = _dump(artifacts)
    run.finished_at = _now()
    state.status = "completed"
    session.flush()
    audit.log(session, action="workflow.finish", target=workflow.id, status="succeeded",
              detail={"run_id": run.id, "nodes": len(artifacts)})
    return run_row(run, artifacts, state)


def _advance(session: Session, workflow: Workflow, graph: dict, run: WorkflowRun,
             state: WorkflowRunState, start_key: str, context_text: str,
             variables: dict, depth: int = 0) -> dict:
    if depth > 3:
        return _fail(session, workflow, run, state, "子流程嵌套超过 3 层")
    nodes = {node["key"]: node for node in graph["nodes"]}
    artifacts: list[dict] = _load(run.artifacts, [])
    current = start_key
    guard = 0
    while current:
        guard += 1
        if guard > 120:
            return _fail(session, workflow, run, state, "单次运行节点数超过上限，疑似死循环")
        node = nodes.get(current)
        if not node:
            return _fail(session, workflow, run, state, f"节点不存在：{current}")
        kind = str(node.get("kind"))
        config = node.get("config") or {}
        state.current_node = current
        state.variables = _dump(variables)
        session.flush()

        trace_start = _now()
        _trace(session, run_id=run.id, node_key=current, event="enter", status="running",
               input_text=context_text)

        if kind in {"start", "join"}:
            _trace(session, run_id=run.id, node_key=current, event="exit", status="ok",
                   started=trace_start, finished=_now())
            current = _next_edge(graph, current, variables)
            continue

        if kind in {"agent", "tool"}:
            instruction = render_template(str(config.get("instruction") or ""), variables)
            prompt = instruction
            if context_text:
                prompt = f"{instruction}\n\n【上游产出】\n{context_text}"
            node_run = WorkflowNodeRun(
                id=new_id("wnode"),
                tenant_id=run.tenant_id,
                run_id=run.id,
                node_key=current,
                agent_key=str(config.get("agent_key") or "default"),
                instruction=instruction,
                status="pending",
                ordinal=len(artifacts),
            )
            session.add(node_run)
            session.flush()
            node_run.status = "running"
            try:
                result = agent_client.run_turn(
                    session, prompt, agent_key=node_run.agent_key, title=current
                )
                node_run.status = "succeeded"
                node_run.output = result.reply
                node_run.executor = result.executor
                if result.note:
                    node_run.error = result.note[:600]
                context_text = result.reply
            except Exception as exc:  # noqa: BLE001
                node_run.status = "failed"
                node_run.error = str(exc)[:600]
                node_run.finished_at = _now()
                session.flush()
                _trace(session, run_id=run.id, node_key=current, event="exit", status="failed",
                       output_text=str(exc), started=trace_start, finished=_now())
                return _fail(session, workflow, run, state, f"节点 {current} 执行失败：{exc}")
            node_run.finished_at = _now()
            session.flush()
            artifacts.append(
                {
                    "node_key": current,
                    "status": node_run.status,
                    "output": node_run.output,
                    "executor": node_run.executor,
                    "error": node_run.error,
                }
            )
            run.artifacts = _dump(artifacts)
            _trace(session, run_id=run.id, node_key=current, event="exit",
                   status=node_run.status, output_text=node_run.output,
                   started=trace_start, finished=node_run.finished_at)
            current = _next_edge(graph, current, variables)
            continue

        if kind == "condition":
            decision = evaluate_condition(str(config.get("expression") or ""), variables)
            _trace(session, run_id=run.id, node_key=current, event="decision",
                   status="true" if decision else "false",
                   input_text=str(config.get("expression") or ""),
                   started=trace_start, finished=_now())
            edges = _outgoing(graph, current)
            chosen = ""
            for edge in edges:
                cond = str(edge.get("condition") or "").strip()
                if cond and evaluate_condition(cond, variables) == decision:
                    chosen = str(edge["to"])
                    break
            if not chosen:
                for edge in edges:
                    if not str(edge.get("condition") or "").strip():
                        chosen = str(edge["to"])
                        break
            if not chosen:
                return _fail(session, workflow, run, state,
                             f"条件节点 {current} 没有匹配的分支")
            current = chosen
            continue

        if kind == "human":
            assignees = [str(item) for item in (config.get("assignees") or []) if str(item)]
            task = HumanTask(
                id=new_id("htask"),
                tenant_id=run.tenant_id,
                workflow_id=workflow.id,
                run_id=run.id,
                node_key=current,
                title=str(config.get("title") or node.get("label") or current)[:200],
                assignees=_dump(assignees),
                role=str(config.get("role") or "")[:32],
                mode=str(config.get("mode") or "any"),
                payload=_dump({"input": context_text[:2000],
                               "variables": {k: v for k, v in variables.items() if k != "input"}}),
            )
            session.add(task)
            state.status = "waiting_human"
            session.flush()
            audit.log(session, action="workflow.human_task.create", target=workflow.id,
                      detail={"task_id": task.id, "run_id": run.id, "assignees": assignees})
            _trace(session, run_id=run.id, node_key=current, event="wait", status="waiting_human",
                   input_text=str(config.get("title") or ""), started=trace_start, finished=_now())
            return run_row(run, artifacts, state)

        if kind == "delay":
            seconds = int(config.get("seconds") or 0)
            if seconds <= 0:
                _trace(session, run_id=run.id, node_key=current, event="exit", status="ok",
                       started=trace_start, finished=_now())
                current = _next_edge(graph, current, variables)
                continue
            state.waiting_until = _now() + timedelta(seconds=seconds)
            state.status = "waiting_delay"
            session.flush()
            _trace(session, run_id=run.id, node_key=current, event="wait",
                   status="waiting_delay", input_text=f"{seconds}s",
                   started=trace_start, finished=_now())
            return run_row(run, artifacts, state)

        if kind == "notify":
            message = render_template(str(config.get("message") or ""), variables)
            audit.log(session, action="workflow.notify", target=workflow.id,
                      detail={"run_id": run.id, "node": current,
                              "channel": str(config.get("channel") or "inbox"),
                              "message": message[:200]})
            _trace(session, run_id=run.id, node_key=current, event="notify", status="ok",
                   output_text=message, started=trace_start, finished=_now())
            current = _next_edge(graph, current, variables)
            continue

        if kind == "subflow":
            target_id = str(config.get("workflow_id") or "")
            nested = start_run(session, target_id, context_text)
            if nested is None:
                return _fail(session, workflow, run, state,
                             f"子流程 {target_id} 没有可执行的图")
            if nested.get("status") != "succeeded":
                return _fail(session, workflow, run, state,
                             f"子流程 {target_id} 未成功：{nested.get('error') or nested.get('status')}")
            outputs = [item.get("output", "") for item in nested.get("artifacts") or []]
            context_text = outputs[-1] if outputs else context_text
            _trace(session, run_id=run.id, node_key=current, event="exit", status="ok",
                   output_text=context_text, started=trace_start, finished=_now())
            current = _next_edge(graph, current, variables)
            continue

        if kind == "parallel":
            branches = _outgoing(graph, current)
            if not branches:
                return _fail(session, workflow, run, state, f"并行节点 {current} 没有分支")
            _trace(session, run_id=run.id, node_key=current, event="fanout", status="ok",
                   input_text=f"{len(branches)} 个分支", started=trace_start, finished=_now())
            for branch in branches:
                current = str(branch["to"])
                break
            continue

        if kind == "end":
            _trace(session, run_id=run.id, node_key=current, event="exit", status="ok",
                   started=trace_start, finished=_now())
            return _finish(session, workflow, run, state, artifacts)

        return _fail(session, workflow, run, state, f"节点类型暂不支持执行：{kind}")

    # 没有后继节点：视为流程结束
    return _finish(session, workflow, run, state, artifacts)


def run_row(run: WorkflowRun, artifacts: list[dict], state: WorkflowRunState | None = None) -> dict:
    return {
        "id": run.id,
        "workflow_id": run.workflow_id,
        "status": run.status,
        "error": run.error,
        "artifacts": artifacts,
        "state": state_row(state) if state else None,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def state_row(row: WorkflowRunState) -> dict:
    return {
        "status": row.status,
        "current_node": row.current_node,
        "version_id": row.version_id,
        "variables": _load(row.variables, {}),
        "waiting_until": row.waiting_until.isoformat() if row.waiting_until else None,
        "suspended_at": row.suspended_at.isoformat() if row.suspended_at else None,
        "resumed_at": row.resumed_at.isoformat() if row.resumed_at else None,
        "terminated_at": row.terminated_at.isoformat() if row.terminated_at else None,
        "reason": row.reason,
    }


# ---------------------------------------------------------------- 人工任务

def list_tasks(session: Session, *, status: str = "", run_id: str = "") -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(HumanTask).where(HumanTask.tenant_id == context.tenant_id)
    if status:
        stmt = stmt.where(HumanTask.status == status)
    if run_id:
        stmt = stmt.where(HumanTask.run_id == run_id)
    rows = session.scalars(stmt.order_by(HumanTask.created_at.desc()))
    return [task_row(session, row) for row in rows]


def task_row(session: Session, row: HumanTask) -> dict:
    signoffs = session.scalars(
        select(HumanTaskSignoff)
        .where(HumanTaskSignoff.task_id == row.id)
        .order_by(HumanTaskSignoff.seq)
    )
    return {
        "id": row.id,
        "workflow_id": row.workflow_id,
        "run_id": row.run_id,
        "node_key": row.node_key,
        "title": row.title,
        "assignees": _load(row.assignees, []),
        "role": row.role,
        "mode": row.mode,
        "status": row.status,
        "due_at": row.due_at.isoformat() if row.due_at else None,
        "payload": _load(row.payload, {}),
        "decision_reason": row.decision_reason,
        "decided_by": row.decided_by,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "escalated_to": row.escalated_to,
        "signoffs": [
            {"signer": item.signer, "decision": item.decision,
             "comment": item.comment, "at": item.created_at.isoformat()}
            for item in signoffs
        ],
        "created_at": row.created_at.isoformat(),
    }


def _task(session: Session, task_id: str) -> HumanTask:
    row = session.get(HumanTask, task_id)
    if not row or row.tenant_id != require(session).tenant_id:
        raise NotFound("人工任务不存在")
    return row


def decide_task(session: Session, task_id: str, *, decision: str, reason: str = "",
                signer: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    task = _task(session, task_id)
    decision = (decision or "").strip()
    if decision not in {"approved", "rejected"}:
        raise ValidationError("决定只能是 approved 或 rejected")
    if task.status not in {"pending", "escalated"}:
        raise Conflict("该任务已经处理")
    signer = (signer or context.user_id or "").strip()
    assignees = [str(item) for item in _load(task.assignees, [])]
    if assignees and signer not in assignees:
        raise ValidationError("当前账号不在该任务的处理人范围内")
    count = len(list(session.scalars(select(HumanTaskSignoff).where(HumanTaskSignoff.task_id == task.id))))
    if task.mode == "sequential" and assignees:
        expected = assignees[min(count, len(assignees) - 1)]
        if signer != expected:
            raise ValidationError(f"顺序会签需要等待 {expected} 先处理")
    existing = session.scalars(
        select(HumanTaskSignoff).where(
            HumanTaskSignoff.task_id == task.id, HumanTaskSignoff.signer == signer
        )
    ).first()
    if existing:
        raise Conflict("你已经处理过该任务")
    session.add(
        HumanTaskSignoff(
            id=new_id("hsign"),
            tenant_id=context.tenant_id,
            task_id=task.id,
            signer=signer,
            decision=decision,
            comment=str(reason or "")[:600],
            seq=count + 1,
        )
    )
    session.flush()
    audit.log(session, action="workflow.human_task.decide", target=task.workflow_id,
              detail={"task_id": task.id, "decision": decision, "signer": signer,
                      "mode": task.mode})

    approved = list(
        session.scalars(
            select(HumanTaskSignoff).where(
                HumanTaskSignoff.task_id == task.id,
                HumanTaskSignoff.decision == "approved",
            )
        )
    )
    rejected = list(
        session.scalars(
            select(HumanTaskSignoff).where(
                HumanTaskSignoff.task_id == task.id,
                HumanTaskSignoff.decision == "rejected",
            )
        )
    )
    settled = False
    final = ""
    if task.mode == "any":
        settled = True
        final = "approved" if decision == "approved" else "rejected"
    elif rejected:
        settled = True
        final = "rejected"
    elif task.mode == "all" and len({row.signer for row in approved}) >= len(assignees):
        settled = True
        final = "approved"
    elif task.mode == "sequential" and len(approved) >= len(assignees):
        settled = True
        final = "approved"
    if not settled:
        return task_row(session, task)

    task.status = final
    task.decision_reason = str(reason or "")[:600]
    task.decided_by = signer
    task.decided_at = _now()
    session.flush()
    run = session.get(WorkflowRun, task.run_id)
    state = _state(session, task.run_id)
    workflow = _workflow(session, task.workflow_id)
    if final == "rejected":
        if run:
            _fail(session, workflow, run, state, "人工任务被拒绝")
        return task_row(session, task)

    graph = _version_graph(session, state.version_id) or resolve_graph(session, task.workflow_id)[0]
    if run and state and graph:
        state.status = "running"
        state.resumed_at = _now()
        session.flush()
        variables = _load(state.variables, {})
        next_key = _next_edge(graph, task.node_key, variables)
        if next_key:
            _advance(session, workflow, graph, run, state, next_key, "", variables)
        else:
            _finish(session, workflow, run, state, _load(run.artifacts, []))
    return task_row(session, session.get(HumanTask, task.id))


def signoff(session: Session, task_id: str, *, action: str, signer: str = "",
            comment: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    task = _task(session, task_id)
    action = (action or "add_signer").strip()
    if action not in {"add_signer", "remove_signer"}:
        raise ValidationError("加签操作只能是 add_signer 或 remove_signer")
    assignees = [str(item) for item in _load(task.assignees, [])]
    signer = (signer or "").strip()
    if not signer:
        raise ValidationError("请指定要加签的人")
    if action == "add_signer":
        if signer in assignees:
            raise Conflict("该处理人已在会签列表中")
        assignees.append(signer)
    else:
        if signer not in assignees:
            raise NotFound("该处理人不在会签列表中")
        if len(assignees) == 1:
            raise ValidationError("至少保留一个处理人")
        assignees.remove(signer)
    task.assignees = _dump(assignees)
    session.flush()
    audit.log(session, action="workflow.signoff", target=task.workflow_id,
              detail={"task_id": task.id, "action": action, "signer": signer,
                      "comment": str(comment or "")[:200]})
    return task_row(session, task)


def escalate_task(session: Session, task_id: str, *, to_user: str = "",
                  reason: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    task = _task(session, task_id)
    if task.status not in {"pending", "escalated"}:
        raise Conflict("该任务已经处理，无法升级")
    to_user = (to_user or "").strip()
    if not to_user:
        raise ValidationError("请指定升级对象")
    task.status = "escalated"
    task.escalated_to = to_user
    assignees = [str(item) for item in _load(task.assignees, [])]
    if to_user not in assignees:
        assignees.append(to_user)
    task.assignees = _dump(assignees)
    session.add(
        TaskReminder(
            id=new_id("trem"),
            tenant_id=context.tenant_id,
            task_id=task.id,
            kind="escalation",
            channel="inbox",
            detail=str(reason or "超时升级")[:600],
            to_user=to_user,
        )
    )
    session.flush()
    audit.log(session, action="workflow.task.escalate", target=task.workflow_id,
              detail={"task_id": task.id, "to": to_user})
    return task_row(session, task)


def remind_task(session: Session, task_id: str, *, channel: str = "inbox",
                detail: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    task = _task(session, task_id)
    if task.status not in {"pending", "escalated"}:
        raise Conflict("该任务已经处理，无法催办")
    row = TaskReminder(
        id=new_id("trem"),
        tenant_id=context.tenant_id,
        task_id=task.id,
        kind="reminder",
        channel=channel or "inbox",
        detail=str(detail or "请尽快处理")[:600],
        to_user="",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="workflow.task.remind", target=task.workflow_id,
              detail={"task_id": task.id, "channel": row.channel})
    return {"task_id": task.id, "kind": row.kind, "channel": row.channel, "detail": row.detail}


# ---------------------------------------------------------------- 运行控制

def _run(session: Session, run_id: str) -> WorkflowRun:
    row = session.get(WorkflowRun, run_id)
    if not row or row.tenant_id != require(session).tenant_id:
        raise NotFound("运行不存在")
    return row


def suspend_run(session: Session, run_id: str, *, reason: str = "") -> dict:
    require_role(session, "member")
    run = _run(session, run_id)
    state = _state(session, run_id)
    if state.status in {"completed", "failed", "terminated"}:
        raise Conflict("已结束的运行不能挂起")
    state.status = "suspended"
    state.suspended_at = _now()
    state.reason = str(reason or "")[:600]
    session.flush()
    audit.log(session, action="workflow.run.suspend", target=run.workflow_id,
              detail={"run_id": run_id})
    return run_row(run, _load(run.artifacts, []), state)


def resume_run(session: Session, run_id: str) -> dict:
    require_role(session, "member")
    run = _run(session, run_id)
    state = _state(session, run_id)
    if state.status == "waiting_human":
        raise Conflict("等待人工任务决定后才能继续")
    if state.status == "waiting_delay":
        due = _naive(state.waiting_until)
        if due and due > _naive(_now()):
            raise Conflict("延时尚未到点")
    if state.status not in {"suspended", "waiting_delay"}:
        raise Conflict("该运行不需要恢复")
    graph = _version_graph(session, state.version_id) or resolve_graph(session, run.workflow_id)[0]
    if not graph:
        raise Conflict("流程图已不存在")
    state.status = "running"
    state.resumed_at = _now()
    session.flush()
    variables = _load(state.variables, {})
    next_key = _next_edge(graph, state.current_node, variables)
    workflow = _workflow(session, run.workflow_id)
    if not next_key:
        return _finish(session, workflow, run, state, _load(run.artifacts, []))
    return _advance(session, workflow, graph, run, state, next_key, "", variables)


def terminate_run(session: Session, run_id: str, *, reason: str = "") -> dict:
    require_role(session, "member")
    run = _run(session, run_id)
    state = _state(session, run_id)
    if state.status in {"completed", "terminated"}:
        raise Conflict("该运行已经结束")
    state.status = "terminated"
    state.terminated_at = _now()
    state.reason = str(reason or "手动终止")[:600]
    run.status = "terminated"
    run.finished_at = _now()
    run.error = state.reason
    session.flush()
    audit.log(session, action="workflow.run.terminate", target=run.workflow_id,
              status="terminated", detail={"run_id": run_id, "reason": state.reason})
    return run_row(run, _load(run.artifacts, []), state)


def compensate_run(session: Session, run_id: str, *, reason: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    run = _run(session, run_id)
    state = _state(session, run_id)
    nodes = list(
        session.scalars(
            select(WorkflowNodeRun).where(
                WorkflowNodeRun.tenant_id == context.tenant_id,
                WorkflowNodeRun.run_id == run_id,
                WorkflowNodeRun.status == "succeeded",
            )
        )
    )
    if not nodes:
        raise Conflict("没有需要补偿的已执行节点")
    created = []
    for node in nodes:
        row = WorkflowCompensation(
            id=new_id("wcmp"),
            tenant_id=context.tenant_id,
            run_id=run_id,
            node_key=node.node_key,
            action="undo",
            status="done",
            detail=str(reason or "补偿回退")[:600],
        )
        session.add(row)
        created.append(row.node_key)
    state.reason = (state.reason + "；已补偿" if state.reason else "已补偿")[:600]
    session.flush()
    audit.log(session, action="workflow.compensate", target=run.workflow_id,
              detail={"run_id": run_id, "nodes": created})
    return {"run_id": run_id, "compensated": created, "count": len(created)}


# ---------------------------------------------------------------- 追踪与回放

def get_trace(session: Session, run_id: str) -> dict:
    require_role(session, "member")
    context = require(session)
    _run(session, run_id)
    rows = list(
        session.scalars(
            select(WorkflowTrace)
            .where(WorkflowTrace.tenant_id == context.tenant_id, WorkflowTrace.run_id == run_id)
            .order_by(WorkflowTrace.seq)
        )
    )
    traces = [
        {
            "seq": row.seq,
            "node_key": row.node_key,
            "event": row.event,
            "status": row.status,
            "input": row.input_excerpt,
            "output": row.output_excerpt,
            "duration_ms": row.duration_ms,
            "at": (row.started_at or row.created_at).isoformat(),
        }
        for row in rows
    ]
    return {
        "run_id": run_id,
        "count": len(traces),
        "duration_ms": sum(item["duration_ms"] for item in traces),
        "traces": traces,
    }


def replay_trace(session: Session, run_id: str) -> dict:
    data = get_trace(session, run_id)
    offset = 0
    frames = []
    for item in data["traces"]:
        offset += item["duration_ms"]
        frames.append({**item, "offset_ms": offset})
    audit.log(session, action="workflow.trace.replay", target=data["run_id"],
              detail={"run_id": run_id, "frames": len(frames)})
    return {"run_id": run_id, "frames": frames, "total_ms": offset}


def list_run_states(session: Session, workflow_id: str) -> list[dict]:
    _workflow(session, workflow_id)
    context = require(session)
    rows = session.scalars(
        select(WorkflowRunState)
        .where(WorkflowRunState.tenant_id == context.tenant_id,
               WorkflowRunState.workflow_id == workflow_id)
        .order_by(WorkflowRunState.created_at.desc())
    )
    return [
        {"run_id": row.run_id, **state_row(row), "created_at": row.created_at.isoformat()}
        for row in rows
    ]
