"""用户仓储：全部读取走租户上下文。"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.tenant_context import tenant_id
from app.models.tenant import User
from app.repositories.base import tenant_scope


def get(session: Session, user_id: str) -> User | None:
    return session.scalars(tenant_scope(session, User).where(User.id == str(user_id))).first()


def get_by_email(session: Session, email: str) -> User | None:
    return session.scalars(tenant_scope(session, User).where(User.email == email.strip().lower())).first()


def list_members(session: Session, *, limit: int = 200) -> list[User]:
    stmt = tenant_scope(session, User).order_by(User.created_at).limit(limit)
    return list(session.scalars(stmt))


def count_members(session: Session) -> int:
    current_tenant = tenant_id(session)
    stmt = select(func.count()).select_from(User).where(User.tenant_id == current_tenant)
    return int(session.scalar(stmt) or 0)


def add(session: Session, user: User) -> User:
    session.add(user)
    session.flush()
    return user


def count_owners(session: Session) -> int:
    current_tenant = tenant_id(session)
    stmt = (
        select(func.count())
        .select_from(User)
        .where(User.tenant_id == current_tenant, User.role == "owner")
    )
    return int(session.scalar(stmt) or 0)
