"""成员额度与模型单价。"""

from __future__ import annotations

from sqlalchemy import Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class MemberQuota(Base, IdMixin, TimestampMixin):
    """成员级月额度；0 表示沿用租户额度。"""

    __tablename__ = "member_quotas"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_member_quota_user"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    monthly_token_limit: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class ModelPrice(Base, IdMixin, TimestampMixin):
    """模型单价：按每千 token 计价，用于用量折算。"""

    __tablename__ = "model_prices"
    __table_args__ = (UniqueConstraint("tenant_id", "model", name="uq_model_price_model"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model: Mapped[str] = mapped_column(String(160), nullable=False)
    input_price_per_1k: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    output_price_per_1k: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="CNY", nullable=False)
