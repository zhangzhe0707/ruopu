"""请求计时：在 ASGI 入口记录单调时钟。

请求截止时间不能从业务函数内部开始计时：鉴权、会话读取、检索都可能因为
数据库被冻结而阻塞，这部分等待同样属于「客户端可能早已超时放弃」的时间。
在 HTTP 入口打一个时间戳，由需要判断截止时间的业务（目前是对话回合）读取。
"""

from __future__ import annotations

import time

# scope["state"] 里的键名；Starlette 的 request.state 读的是同一个 dict
REQUEST_STARTED_KEY = "request_started"

# 单独抽出便于测试替换
_monotonic = time.monotonic


class RequestTimingMiddleware:
    """纯 ASGI 中间件：只往 scope 写一个时间戳，不包裹响应体，不影响流式接口。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "http":
            state = scope.get("state")
            if state is None:
                state = {}
                scope["state"] = state
            state[REQUEST_STARTED_KEY] = _monotonic()
        await self.app(scope, receive, send)
