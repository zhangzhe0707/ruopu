"""熔断与上游限流是否真的接在调用链上。

此前的缺口：`record_failure` / 熔断状态只由手工接口改动，真实上游连续失败并不会跳闸，
所以「熔断」在运行态等于没生效。这里用一个本地假上游制造 500/429/200 三种响应来验证接线。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core.config import reload_settings
from app.core.errors import AppError
from app.services import governance, model_gateway
from tests.conftest import register_tenant, tenant_session


class _Handler(BaseHTTPRequestHandler):
    status = 500
    retry_after = ""
    calls = 0

    def do_POST(self):  # noqa: N802 - http.server 约定
        type(self).calls += 1
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if type(self).status == 200:
            payload = {
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "好"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            }
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(type(self).status)
        if type(self).retry_after:
            self.send_header("Retry-After", type(self).retry_after)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":"upstream boom"}')

    def log_message(self, *args):  # noqa: ANN002 - 静默
        return


@pytest.fixture()
def upstream(monkeypatch):
    _Handler.status = 500
    _Handler.retry_after = ""
    _Handler.calls = 0
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    reload_settings()
    try:
        yield _Handler
    finally:
        server.shutdown()


def _call(tenant_id: str, *, expect_error: bool = True) -> str:
    """发一轮调用；模拟请求收尾时的提交（熔断记录必须落库才有意义）。"""

    with tenant_session(tenant_id) as session:
        message = ""
        if expect_error:
            with pytest.raises(AppError) as exc:
                model_gateway.complete(session, [{"role": "user", "content": "ping"}], agent_key="breaker-test")
            message = str(exc.value)
        else:
            model_gateway.complete(session, [{"role": "user", "content": "ping"}], agent_key="breaker-test")
        session.commit()
        return message


def test_breaker_trips_after_threshold_and_stops_calling_upstream(client, upstream):
    owner = register_tenant(client, email="brk1@acme.test", tenant_name="熔断")
    tenant_id = owner["tenant"]["id"]

    for _ in range(3):
        _call(tenant_id)

    with tenant_session(tenant_id) as session:
        assert governance.breaker_state(session, "fake-model") == "open"

    calls_before = upstream.calls
    message = _call(tenant_id)
    assert "熔断" in message
    # 已经打开之后不应继续打上游
    assert upstream.calls == calls_before


def test_upstream_429_reports_retry_after(client, upstream):
    owner = register_tenant(client, email="brk2@acme.test", tenant_name="限流")
    upstream.status = 429
    upstream.retry_after = "7"
    message = _call(owner["tenant"]["id"])
    assert "限流" in message
    assert "7" in message


def test_success_resets_failure_counter(client, upstream):
    owner = register_tenant(client, email="brk3@acme.test", tenant_name="恢复")
    tenant_id = owner["tenant"]["id"]

    _call(tenant_id)  # 第 1 次失败（阈值 3，尚未跳闸）
    with tenant_session(tenant_id) as session:
        row = governance._breaker(session, "fake-model")
        assert row is not None and row.failures == 1

    upstream.status = 200
    _call(tenant_id, expect_error=False)

    with tenant_session(tenant_id) as session:
        row = governance._breaker(session, "fake-model")
        assert row is not None and row.failures == 0
        assert governance.breaker_state(session, "fake-model") == "closed"
