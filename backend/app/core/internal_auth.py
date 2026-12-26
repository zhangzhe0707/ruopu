"""内部服务鉴权：agent-runtime 调用平台内部接口时使用。"""

from __future__ import annotations

from app.core.config import get_settings
from app.core.errors import Unauthorized


def require_internal_token(token: str | None) -> None:
    expected = get_settings().internal_service_token
    if not token or token != expected:
        raise Unauthorized("内部服务令牌无效")
