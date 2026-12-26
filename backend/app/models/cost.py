"""成本计量能力域模型（FR-COST-001..007）。

与既有 `billing.py` 的关系：`model_prices` 与 `member_quotas` 保持不变，
本模块在其上加「版本、分摊、账单、预算、分析、更正」六层。
计量流水 `usage_records` 不被改写：更正以追加记录表达，历史不可篡改。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class UsageMeter(Base, IdMixin, TimestampMixin):
    """计量器：声明「按什么维度计、用什么单位」。"""

    __tablename__ = "usage_meters"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_usage_meter_name"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension: Mapped[str] = mapped_column(String(24), default="total_tokens", nullable=False)
    unit: Mapped[str] = mapped_column(String(24), default="tokens", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class PriceCatalogVersion(Base, IdMixin, TimestampMixin):
    """价格目录版本：每次改价留一份快照，便于回溯历史账单口径。"""

    __tablename__ = "price_catalog_versions"
    __table_args__ = (UniqueConstraint("tenant_id", "version", name="uq_price_version"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)


class CostAllocation(Base, IdMixin, TimestampMixin):
    """成本分摊结果：一次运行按维度落到多行。"""

    __tablename__ = "cost_allocations"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    dimension: Mapped[str] = mapped_column(String(24), nullable=False)
    key: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="CNY", nullable=False)
    priced: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Invoice(Base, IdMixin, TimestampMixin):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("tenant_id", "number", name="uq_invoice_number"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    number: Mapped[str] = mapped_column(String(48), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="CNY", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="issued", nullable=False)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class InvoiceLine(Base, IdMixin, TimestampMixin):
    __tablename__ = "invoice_lines"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    invoice_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    dimension: Mapped[str] = mapped_column(String(24), default="model", nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="CNY", nullable=False)


class Budget(Base, IdMixin, TimestampMixin):
    """预算：按团队/成员/模型设限额与告警阈值。"""

    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("tenant_id", "scope", "key", name="uq_budget_scope_key"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(24), default="tenant", nullable=False)
    key: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    period: Mapped[str] = mapped_column(String(16), default="monthly", nullable=False)
    limit_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="CNY", nullable=False)
    threshold: Mapped[int] = mapped_column(Integer, default=80, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CostAnalysis(Base, IdMixin, TimestampMixin):
    """成本分析快照：按窗口生成一次，内容为 JSON。"""

    __tablename__ = "cost_analyses"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    window_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    payload: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class UsageCorrection(Base, IdMixin, TimestampMixin):
    """计量更正：只追加，不改原流水；对账时作为调整项。"""

    __tablename__ = "usage_corrections"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    usage_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    delta_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    delta_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="applied", nullable=False)
