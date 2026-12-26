"""对话会话与消息。"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class ChatSession(Base, IdMixin, TimestampMixin):
    __tablename__ = "chat_sessions"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), default="新对话", nullable=False)
    agent_key: Mapped[str] = mapped_column(String(64), default="default", nullable=False)
    runtime_session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    last_channel: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    last_active_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)


class ChatMessage(Base, IdMixin, TimestampMixin):
    __tablename__ = "chat_messages"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    channel: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    transport: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    citations: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    tool_events: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="complete", nullable=False)
    error: Mapped[str] = mapped_column(String(600), default="", nullable=False)
