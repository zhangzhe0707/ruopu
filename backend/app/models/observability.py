"""可观测能力域模型（FR-OBS-001..010）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class MessageFeedback(Base, IdMixin, TimestampMixin):
    __tablename__ = "message_feedback"
    __table_args__ = (UniqueConstraint("tenant_id", "message_id", "user_id", name="uq_msg_feedback"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    message_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    rating: Mapped[str] = mapped_column(String(8), default="up", nullable=False)
    comment: Mapped[str] = mapped_column(String(600), default="", nullable=False)


class TraceSpan(Base, IdMixin, TimestampMixin):
    __tablename__ = "trace_spans"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    span_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attrs: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class RetrievalMetric(Base, IdMixin, TimestampMixin):
    __tablename__ = "retrieval_metrics"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    snapshot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    searches: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    answered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    refused: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    avg_top_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    refusal_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)


class AnswerFeedback(Base, IdMixin, TimestampMixin):
    __tablename__ = "answer_feedback"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    message_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), default="unreviewed", nullable=False)
    note: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    reviewer: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UsageBreakdown(Base, IdMixin, TimestampMixin):
    __tablename__ = "usage_breakdowns"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    day: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class WorkflowRunMetric(Base, IdMixin, TimestampMixin):
    __tablename__ = "workflow_run_metrics"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    day: Mapped[str] = mapped_column(String(16), nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    runs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    avg_duration_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)


class AlertRule(Base, IdMixin, TimestampMixin):
    __tablename__ = "alert_rules"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_alert_rule"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    metric: Mapped[str] = mapped_column(String(40), nullable=False)
    comparator: Mapped[str] = mapped_column(String(4), default=">", nullable=False)
    threshold: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    channel: Mapped[str] = mapped_column(String(24), default="inbox", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AlertEvent(Base, IdMixin, TimestampMixin):
    __tablename__ = "alert_events"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    rule_key: Mapped[str] = mapped_column(String(80), nullable=False)
    metric: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    detail: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    acked_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class LogEntry(Base, IdMixin, TimestampMixin):
    __tablename__ = "log_entries"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    level: Mapped[str] = mapped_column(String(8), default="info", nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    turn_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class ReportSubscription(Base, IdMixin, TimestampMixin):
    __tablename__ = "report_subscriptions"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_report_sub"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="weekly", nullable=False)
    recipients: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class RetentionPolicy(Base, IdMixin, TimestampMixin):
    __tablename__ = "retention_policies"
    __table_args__ = (UniqueConstraint("tenant_id", "data_type", name="uq_retention"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    data_type: Mapped[str] = mapped_column(String(40), nullable=False)
    days: Mapped[int] = mapped_column(Integer, default=180, nullable=False)
    action: Mapped[str] = mapped_column(String(16), default="delete", nullable=False)
    mask_fields: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
