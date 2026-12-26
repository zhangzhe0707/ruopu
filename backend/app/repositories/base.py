"""仓储公共工具：租户过滤由上下文强制注入。"""

from __future__ import annotations

from typing import TypeVar

from sqlalchemy import Select, select

from app.core.errors import NotFound
from app.core.tenant_context import tenant_id

ModelT = TypeVar("ModelT")


def tenant_scope(session, model: type[ModelT]) -> Select:
    """返回已注入当前租户条件的 select，调用方无法跳过。"""

    return select(model).where(model.tenant_id == tenant_id(session))  # type: ignore[attr-defined]


def assert_same_tenant(session, value: str) -> None:
    if str(value) != tenant_id(session):
        raise NotFound("资源不存在")
