"""数据源接入能力域模型（FR-DS-001..010）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class DataSource(Base, IdMixin, TimestampMixin):
    __tablename__ = "data_sources"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_source_name"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="file", nullable=False)
    owner: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    data_level: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)
    connect_mode: Mapped[str] = mapped_column(String(24), default="pull", nullable=False)
    sync_mode: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    auth_basis: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    config: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    last_cursor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DataSourceConnector(Base, IdMixin, TimestampMixin):
    __tablename__ = "data_source_connectors"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="file", nullable=False)
    config: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_ok: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_test_detail: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class ConnectorKind(Base, IdMixin, TimestampMixin):
    __tablename__ = "connector_kinds"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", name="uq_connector_kind"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    label: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    transport: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class InboundEndpoint(Base, IdMixin, TimestampMixin):
    __tablename__ = "inbound_endpoints"
    __table_args__ = (UniqueConstraint("tenant_id", "token", name="uq_inbound_token"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    token: Mapped[str] = mapped_column(String(64), nullable=False)
    secret: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    field_map: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)


class CrawlJob(Base, IdMixin, TimestampMixin):
    __tablename__ = "crawl_jobs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    url: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    pages: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class SyncJob(Base, IdMixin, TimestampMixin):
    __tablename__ = "sync_jobs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="full", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cursor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    # 入站幂等：调用方给的 Idempotency-Key，以及请求体的内容指纹。
    # Webhook 没有天然的幂等性，超时重试就会重复入库；两级键分别覆盖
    # 「调用方显式声明同一请求」和「同一内容短时间重发」两种场景。
    idem_key: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncRun(Base, IdMixin, TimestampMixin):
    __tablename__ = "sync_runs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    job_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="full", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    objects: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    documents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SourceAclMapping(Base, IdMixin, TimestampMixin):
    __tablename__ = "source_acl_mappings"
    __table_args__ = (UniqueConstraint("tenant_id", "source_id", "subject", name="uq_source_acl"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(24), default="department", nullable=False)
    subject: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    classification: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)
    permission: Mapped[str] = mapped_column(String(16), default="read", nullable=False)


class SyncDeadLetter(Base, IdMixin, TimestampMixin):
    __tablename__ = "sync_dead_letters"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    object_key: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    payload: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)


class SourceLineage(Base, IdMixin, TimestampMixin):
    __tablename__ = "source_lineage"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    object_key: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    fields: Mapped[str] = mapped_column(Text, default="[]", nullable=False)


class SourceHealth(Base, IdMixin, TimestampMixin):
    __tablename__ = "source_health"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    failure_streak: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class SourceSnapshot(Base, IdMixin, TimestampMixin):
    """一次浏览/同步看到的对象快照。

    增量同步靠它判断「这个文件/对象是否变过」，而不是靠时间戳猜：
    指纹由 size + mtime 组成，路径相对数据源根目录保存，保留目录层级。
    """

    __tablename__ = "source_snapshots"
    __table_args__ = (UniqueConstraint("tenant_id", "source_id", "path", name="uq_source_snapshot"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    path: Mapped[str] = mapped_column(String(400), nullable=False)
    name: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(80), default="", nullable=False)
