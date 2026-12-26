"""统一业务异常。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, detail: Any = None, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        if code:
            self.code = code

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": {"code": self.code, "message": self.message}}
        if self.detail is not None:
            payload["error"]["detail"] = self.detail
        return payload


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"


class Unauthorized(AppError):
    status_code = 401
    code = "unauthorized"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"


class NotFound(AppError):
    status_code = 404
    code = "not_found"


class Conflict(AppError):
    status_code = 409
    code = "conflict"


class QuotaExceeded(AppError):
    status_code = 429
    code = "quota_exceeded"


class RateLimited(AppError):
    """请求频率超限（与「配额用尽」区分：配额是额度，限速是短时防爆破）。"""

    status_code = 429
    code = "rate_limited"

    def __init__(self, message: str, *, retry_after: int = 60, detail: Any = None) -> None:
        super().__init__(message, detail=detail)
        # 响应头里的 Retry-After：客户端据此等待，而不是盲目重试继续加重锁定。
        self.retry_after = max(1, int(retry_after))


class UpstreamError(AppError):
    status_code = 502
    code = "upstream_error"


def sanitized_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 FastAPI/Pydantic 的校验错误收敛成可供前端定位的字段。

    默认 422 响应会带 ``input``（以及部分 ``ctx``），请求体里未声明的
    ``secret`` / ``api_key`` 等字段会原样回显到响应和访问日志，等于把
    凭据写进错误信息。只保留定位字段所需的 type / loc / msg；`msg` 是
    Pydantic 的固定文案，不包含用户输入。
    """

    cleaned: list[dict[str, Any]] = []
    for error in errors:
        location = error.get("loc") or ()
        cleaned.append(
            {
                "type": str(error.get("type") or "value_error"),
                "loc": [str(part) for part in location],
                "msg": str(error.get("msg") or "输入值不符合要求"),
            }
        )
    return cleaned
