"""租户仓储。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tenant import Tenant


def get_by_id(session: Session, tenant_id: str) -> Tenant | None:
    return session.get(Tenant, tenant_id)


def get_by_slug(session: Session, slug: str) -> Tenant | None:
    return session.scalars(select(Tenant).where(Tenant.slug == slug)).first()


def list_all(session: Session, *, limit: int = 100) -> list[Tenant]:
    return list(session.scalars(select(Tenant).order_by(Tenant.created_at).limit(limit)))


def count(session: Session) -> int:
    return int(session.scalar(select(Tenant).with_only_columns(Tenant.id).count()) or 0)

