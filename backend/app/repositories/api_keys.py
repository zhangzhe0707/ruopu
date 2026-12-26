"""API Key 仓储。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tenant import ApiKey
from app.repositories.base import tenant_scope


def list_keys(session: Session, *, user_id: str | None = None) -> list[ApiKey]:
    stmt = tenant_scope(session, ApiKey).order_by(ApiKey.created_at.desc())
    if user_id:
        stmt = stmt.where(ApiKey.user_id == str(user_id))
    return list(session.scalars(stmt))


def get_by_prefix(session: Session, prefix: str) -> ApiKey | None:
    """按前缀全局查找（鉴权早期阶段还没有租户上下文）。"""

    stmt = select(ApiKey).where(ApiKey.prefix == prefix, ApiKey.revoked_at.is_(None))
    return session.scalars(stmt).first()


def get_for_user(session: Session, key_id: str, *, user_id: str) -> ApiKey | None:
    """当前租户内、属于指定用户的密钥。越权访问因此表现为 404。"""

    stmt = tenant_scope(session, ApiKey).where(ApiKey.id == str(key_id), ApiKey.user_id == str(user_id))
    return session.scalars(stmt).first()


def add(session: Session, key: ApiKey) -> ApiKey:
    session.add(key)
    session.flush()
    return key
