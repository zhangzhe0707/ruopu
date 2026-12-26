"""产品元信息（免登录）。

除了版本与形态，这里还暴露一个状态位 `initialized`：私有化部署装完之后
必须由第一个管理员完成初始化，前端要根据它决定「显示初始化表单」还是
「显示登录」。判断它必须在跨租户作用域里查，否则开启行级安全后 count 恒为 0，
系统明明已经初始化过，前端还会一直引导再初始化一次。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import db_session
from app.core.config import get_settings
from app.core.tenant_context import system_scope
from app.models.tenant import User

logger = logging.getLogger("ruopu")

router = APIRouter()


def _initialized(session: Session) -> bool:
    """系统内是否已有账号。

    出错时按「已初始化」返回：宁可让访问者走登录，也不要因为一次查询失败
    就把初始化入口重新暴露出来——那会诱导重复初始化，报错还很难懂。
    """

    try:
        with system_scope(session, "meta_initialized_probe"):
            total = int(session.scalar(select(func.count()).select_from(User)) or 0)
        return total > 0
    except Exception:  # noqa: BLE001
        logger.warning("初始化状态探测失败，按已初始化处理", exc_info=True)
        return True


@router.get("/meta")
def meta(session: Session = Depends(db_session)) -> dict:
    settings = get_settings()
    return {
        "product": settings.app_name,
        "version": settings.version,
        "sales_mode": settings.sales_mode,
        "self_signup": settings.allows_self_signup,
        # 私有化形态下前端据此决定是否展示「初始化」表单
        "initialized": _initialized(session),
        "features": {
            "tenancy": True,
            "chat": True,
            "knowledge": True,
            "skills": True,
            "orchestration": True,
            "schedules": True,
            "quota": True,
            "audit": True,
        },
    }
