"""用量计量与租户级模型配置。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class UsageRecord(Base, IdMixin, TimestampMixin):
    """每次模型调用的计量流水；配额与报表都从这里汇总。"""

    __tablename__ = "usage_records"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    agent_key: Mapped[str] = mapped_column(String(64), default="default", nullable=False, index=True)
    # DSH 运行时自己的会话号（诊断用）；平台任务/聊天会话号单独记录，
    # 否则任务级费用无法从用量流水归集。
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    chat_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(32), default="gateway", nullable=False)
    provider_model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="ok", nullable=False)


class TenantModelConfig(Base, IdMixin, TimestampMixin):
    """租户级模型覆盖；密钥只存环境变量名，不落库。"""

    __tablename__ = "tenant_model_configs"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_tenant_model_config_tenant"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    base_url: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    api_key_env: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    # BYOK 加密凭据：Fernet 密文 + 掩码提示。明文永不落库、永不出接口。
    secret_ciphertext: Mapped[str] = mapped_column(Text, default="", nullable=False)
    secret_hint: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
