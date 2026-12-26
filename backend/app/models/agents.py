"""多智能体协同能力域模型（FR-MA-001..008）。

平台仍只有一个 Agent 内核（DSH），这里定义的是「协作层」：
每个智能体是同一内核上的一组角色设定与工具白名单，计划把目标拆成分派，
分派可以并行执行，过程通过共享消息与交接包传递，冲突需要显式裁决。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class Agent(Base, IdMixin, TimestampMixin):
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_agent_key"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tools: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class AgentPlan(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_plans"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    goal: Mapped[str] = mapped_column(Text, default="", nullable=False)
    steps: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class AgentAssignment(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_assignments"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    plan_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    step_key: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    agent_key: Mapped[str] = mapped_column(String(64), nullable=False)
    parallel_group: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    input_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    output: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentMessage(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_messages"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    sender: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient: Mapped[str] = mapped_column(String(64), default="all", nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="note", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    refs: Mapped[str] = mapped_column(Text, default="[]", nullable=False)


class ToolValidation(Base, IdMixin, TimestampMixin):
    __tablename__ = "tool_validations"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    skill_key: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    tool_call_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    output: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    issues: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    checked_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class AgentConflict(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_conflicts"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    topic: Mapped[str] = mapped_column(String(120), nullable=False)
    positions: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    resolution: Mapped[str] = mapped_column(Text, default="", nullable=False)
    resolved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentTakeover(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_takeovers"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    agent_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="requested", nullable=False)
    operator: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reason: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentMetric(Base, IdMixin, TimestampMixin):
    __tablename__ = "agent_metrics"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    agent_key: Mapped[str] = mapped_column(String(64), nullable=False)
    tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    handoffs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    conflicts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    avg_duration_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
