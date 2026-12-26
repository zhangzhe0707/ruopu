"""租户管理、开放能力与开发者能力域模型（FR-ADM-001..008 / FR-DEV-002..007）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class TenantLifecycleEvent(Base, IdMixin, TimestampMixin):
    __tablename__ = "tenant_lifecycle_events"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    to_status: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class Department(Base, IdMixin, TimestampMixin):
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_dept_name"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    parent_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class UserAttribute(Base, IdMixin, TimestampMixin):
    __tablename__ = "user_attributes"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_user_attr"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    department: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    job_level: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    data_level: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)
    title: Mapped[str] = mapped_column(String(120), default="", nullable=False)


class Role(Base, IdMixin, TimestampMixin):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_role_key"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(48), nullable=False)
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    description: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class RolePermission(Base, IdMixin, TimestampMixin):
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("tenant_id", "role_key", "permission", name="uq_role_perm"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    role_key: Mapped[str] = mapped_column(String(48), index=True, nullable=False)
    permission: Mapped[str] = mapped_column(String(64), nullable=False)


class IdpConfig(Base, IdMixin, TimestampMixin):
    __tablename__ = "idp_configs"
    __table_args__ = (UniqueConstraint("tenant_id", "provider", name="uq_idp_provider"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    issuer: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    client_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    secret_env: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    mode: Mapped[str] = mapped_column(String(24), default="local_oidc", nullable=False)
    mfa_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class MfaFactor(Base, IdMixin, TimestampMixin):
    __tablename__ = "mfa_factors"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "kind", name="uq_mfa_factor"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="totp", nullable=False)
    secret_env: Mapped[str] = mapped_column(String(120), nullable=False)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ConfigEntry(Base, IdMixin, TimestampMixin):
    __tablename__ = "config_entries"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_config_key"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="feature", nullable=False)
    secret: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DataExportJob(Base, IdMixin, TimestampMixin):
    __tablename__ = "data_export_jobs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    data_type: Mapped[str] = mapped_column(String(40), nullable=False)
    fmt: Mapped[str] = mapped_column(String(16), default="json", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    note: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    requested_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class SystemVersion(Base, IdMixin, TimestampMixin):
    __tablename__ = "system_versions"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class SdkVersion(Base, IdMixin, TimestampMixin):
    __tablename__ = "sdk_versions"
    __table_args__ = (UniqueConstraint("tenant_id", "name", "version", name="uq_sdk_version"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    checksum: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    notes: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    published_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class ToolSchema(Base, IdMixin, TimestampMixin):
    __tablename__ = "tool_schemas"
    __table_args__ = (UniqueConstraint("tenant_id", "skill_key", name="uq_tool_schema"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    skill_key: Mapped[str] = mapped_column(String(80), nullable=False)
    schema: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class EventSubscription(Base, IdMixin, TimestampMixin):
    __tablename__ = "event_subscriptions"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_event_sub"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    events: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    target_url: Mapped[str] = mapped_column(String(400), nullable=False)
    secret_env: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class SandboxRun(Base, IdMixin, TimestampMixin):
    __tablename__ = "sandbox_runs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    language: Mapped[str] = mapped_column(String(24), default="python", nullable=False)
    code_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="not_started", nullable=False)
    executed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    requested_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class App(Base, IdMixin, TimestampMixin):
    __tablename__ = "apps"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_app_key"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)


class AppRelease(Base, IdMixin, TimestampMixin):
    __tablename__ = "app_releases"
    __table_args__ = (UniqueConstraint("tenant_id", "app_id", "version", name="uq_app_release"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    app_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    notes: Mapped[str] = mapped_column(String(600), default="", nullable=False)


class DeveloperAccount(Base, IdMixin, TimestampMixin):
    __tablename__ = "developer_accounts"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_dev_account"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    rpm: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    daily_tokens: Mapped[int] = mapped_column(Integer, default=200000, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
