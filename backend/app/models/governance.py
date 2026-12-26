"""模型治理能力域模型（FR-MDL-001..010）。

凭据边界：本模块只保存「密钥所在的环境变量名」，永不保存明文密钥；
轮换动作只改指向与时间，是否可用由进程环境决定并如实回报。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class ModelCatalog(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_catalog"
    __table_args__ = (UniqueConstraint("tenant_id", "model_id", name="uq_model_catalog"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    label: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    context_window: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    modalities: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class ModelCredential(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_credentials"
    __table_args__ = (UniqueConstraint("tenant_id", "provider", name="uq_model_cred"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    env_var: Mapped[str] = mapped_column(String(120), nullable=False)
    present: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class ModelCapability(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_capabilities"
    __table_args__ = (UniqueConstraint("tenant_id", "model_id", "capability", name="uq_model_cap"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    capability: Mapped[str] = mapped_column(String(32), nullable=False)
    supported: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class ModelRoute(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_routes"
    __table_args__ = (UniqueConstraint("tenant_id", "capability", name="uq_model_route"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    capability: Mapped[str] = mapped_column(String(32), nullable=False)
    chain: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ModelBreaker(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_breakers"
    __table_args__ = (UniqueConstraint("tenant_id", "model_id", name="uq_model_breaker"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[str] = mapped_column(String(16), default="closed", nullable=False)
    failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class RateLimit(Base, IdMixin, TimestampMixin):
    __tablename__ = "rate_limits"
    __table_args__ = (UniqueConstraint("tenant_id", "scope", "scope_key", name="uq_rate_limit"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="tenant", nullable=False)
    scope_key: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    rpm: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    daily_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    concurrent: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class GenerationEvent(Base, IdMixin, TimestampMixin):
    __tablename__ = "generation_events"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    chat_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    turn_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="start", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    payload: Mapped[str] = mapped_column(Text, default="", nullable=False)


class PromptTemplate(Base, IdMixin, TimestampMixin):
    __tablename__ = "prompt_templates"
    __table_args__ = (UniqueConstraint("tenant_id", "key", "version", name="uq_prompt_tpl"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    variables: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class SafetyRule(Base, IdMixin, TimestampMixin):
    __tablename__ = "safety_rules"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_safety_rule"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    pattern: Mapped[str] = mapped_column(String(300), nullable=False)
    action: Mapped[str] = mapped_column(String(16), default="mask", nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="pii", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class SafetyEvent(Base, IdMixin, TimestampMixin):
    __tablename__ = "safety_events"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    rule_key: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(16), default="mask", nullable=False)
    snippet: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    target: Mapped[str] = mapped_column(String(80), default="", nullable=False)


class ModelEvalRun(Base, IdMixin, TimestampMixin):
    __tablename__ = "model_eval_runs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    model_ids: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    results: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    scores: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
