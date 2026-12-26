"""回合权威状态。

为什么要有这张表：会话文件在运行时侧，后端只有 chat_messages。一旦后端在
「已写入用户消息、尚未写入助手消息」之间死亡，库里的记录无法区分「从未开始」
与「执行到一半」。runtime_turns 就是这条时间线上的权威记录：

    pending ──► running ──► completed
                    ├────► failed
                    └────► cancelled

`pending` / `running` 且心跳超时的行，即崩溃遗留的悬挂回合，由对账流程处理。
时间列统一存朴素 UTC（与 usage_records 同口径），便于 SQLite 与 PostgreSQL
用同一套比较逻辑。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class RuntimeTurn(Base, TimestampMixin):
    __tablename__ = "runtime_turns"

    turn_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    claim_token: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(String(600), default="", nullable=False)
