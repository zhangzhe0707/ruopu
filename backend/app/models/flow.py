"""流程编排能力域模型（FR-WF-001..012）。

与既有 `orchestration.py` 的关系：既有的 Workflow.definition 是一个步骤数组，
服务于 sequential / parallel / supervisor 三种拓扑。本模块在其上加一层「图」：
节点有类型与端口，边有分支条件，运行以图为准；既有接口语义保持不变，
没有图的流程仍按旧路径执行。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class WorkflowVersion(Base, IdMixin, TimestampMixin):
    """流程版本：每次保存一份图快照，发布与回滚都以版本为单位。"""

    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("tenant_id", "workflow_id", "version", name="uq_wf_version"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    definition: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowGraph(Base, IdMixin, TimestampMixin):
    """画布当前图：节点、连线与布局，revision 每次保存 +1。"""

    __tablename__ = "workflow_graphs"
    __table_args__ = (UniqueConstraint("tenant_id", "workflow_id", name="uq_wf_graph"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    nodes: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    edges: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class WorkflowNodeDef(Base, IdMixin, TimestampMixin):
    """节点类型注册表：内置类型播种，租户可注册自定义类型。"""

    __tablename__ = "workflow_node_defs"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", name="uq_wf_node_kind"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(24), default="action", nullable=False)
    config_schema: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class WorkflowVariable(Base, IdMixin, TimestampMixin):
    """流程变量：条件节点与指令模板都从这里取值。"""

    __tablename__ = "workflow_variables"
    __table_args__ = (UniqueConstraint("tenant_id", "workflow_id", "name", name="uq_wf_var"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[str] = mapped_column(String(16), default="string", nullable=False)
    default_value: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="run", nullable=False)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class HumanTask(Base, IdMixin, TimestampMixin):
    """人工任务：流程跑到 human 节点时生成，等待人做决定。"""

    __tablename__ = "human_tasks"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    node_key: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    assignees: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="any", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    decision_reason: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    decided_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_to: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class HumanTaskSignoff(Base, IdMixin, TimestampMixin):
    """会签记录：同一任务可有多条，mode 决定何时算通过。"""

    __tablename__ = "human_task_signoffs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    task_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    signer: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class TaskReminder(Base, IdMixin, TimestampMixin):
    """催办与升级记录：谁在什么时候因为超时被提醒或被升级到谁。"""

    __tablename__ = "task_reminders"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    task_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="reminder", nullable=False)
    channel: Mapped[str] = mapped_column(String(24), default="inbox", nullable=False)
    detail: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    to_user: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class WorkflowCompensation(Base, IdMixin, TimestampMixin):
    """补偿动作：失败或终止后对已执行节点做回退，逐条留痕。"""

    __tablename__ = "workflow_compensations"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    node_key: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(80), default="undo", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="done", nullable=False)
    detail: Mapped[str] = mapped_column(String(600), default="", nullable=False)


class WorkflowRunState(Base, IdMixin, TimestampMixin):
    """运行状态快照：挂起、恢复、终止与等待人工/延时的当前状态。"""

    __tablename__ = "workflow_run_states"
    __table_args__ = (UniqueConstraint("tenant_id", "run_id", name="uq_wf_run_state"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="running", nullable=False)
    version_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    current_node: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    variables: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    waiting_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terminated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str] = mapped_column(String(600), default="", nullable=False)


class WorkflowTrace(Base, IdMixin, TimestampMixin):
    """节点级追踪：进入、产出、决定与耗时可回放。"""

    __tablename__ = "workflow_traces"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    node_key: Mapped[str] = mapped_column(String(80), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    event: Mapped[str] = mapped_column(String(24), default="enter", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    input_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    output_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class WorkflowRole(Base, IdMixin, TimestampMixin):
    """流程角色：设计、运行、审批分离，同一人不得同时承担冲突职责。"""

    __tablename__ = "workflow_roles"
    __table_args__ = (UniqueConstraint("tenant_id", "workflow_id", "role", "user_id", name="uq_wf_role"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    permissions: Mapped[str] = mapped_column(Text, default="[]", nullable=False)


class WorkflowRelease(Base, IdMixin, TimestampMixin):
    """发布记录：全量或按比例灰度，可回滚到上一发布。"""

    __tablename__ = "workflow_releases"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy: Mapped[str] = mapped_column(String(16), default="all", nullable=False)
    percent: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
