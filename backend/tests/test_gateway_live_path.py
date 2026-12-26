"""验证非桩（真实）路径：用本地假上游模拟 OpenAI 兼容响应。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core.tenant_context import TenantContext, bound


class _Handler(BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self):  # noqa: N802 - http.server 约定
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).received.append(
            {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
        )
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in ["你好", "，", "这是假上游"]:
                chunk = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            usage = {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 5}}
            self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return

        payload = {
            "id": "chatcmpl-test",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "假上游回答"}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 6, "total_tokens": 17},
        }
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):  # noqa: ANN002 - 静默
        return


@pytest.fixture()
def fake_upstream():
    _Handler.received = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()


def _configure(monkeypatch, base_url: str):
    from app.core import db
    from app.core.config import reload_settings

    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    reload_settings()
    db.reset_engine()


def test_live_completion_uses_upstream_and_meters(client, fake_upstream, monkeypatch):
    server, base_url = fake_upstream
    _configure(monkeypatch, base_url)

    from tests.conftest import auth_headers, register_tenant

    owner = register_tenant(client, email="owner@live.test", tenant_name="Live")
    response = client.post("/api/diagnostics/model/probe", headers=auth_headers(owner))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["mode"] == "live"
    assert payload["channel"]["kind"] == "platform"
    assert payload["sample"] == "假上游回答"
    assert payload["usage"] == {"prompt_tokens": 11, "completion_tokens": 6}

    assert _Handler.received, "应向上游发出至少一次请求"
    first = _Handler.received[0]
    assert first["path"].endswith("/chat/completions")
    assert first["auth"] == "Bearer test-key"
    assert first["body"]["model"] == "fake-model"

    usage = client.get("/api/usage/summary", headers=auth_headers(owner)).json()
    assert usage["tokens_used"] == 17


def test_live_stream_forwards_deltas(client, fake_upstream, monkeypatch):
    server, base_url = fake_upstream
    _configure(monkeypatch, base_url)

    from tests.conftest import register_tenant

    owner = register_tenant(client, email="owner@stream2.test", tenant_name="LiveStream")
    response = client.post(
        "/api/internal/model/stream",
        headers={
            "X-Internal-Token": "test-internal-token",
            "X-Tenant-Id": owner["tenant"]["id"],
        },
        json={"messages": [{"role": "user", "content": "你好"}], "agent_key": "default"},
    )
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.strip().splitlines() if line.strip()]
    kinds = [event["type"] for event in events]
    assert kinds[0] == "start"
    assert events[0]["channel"] == "platform"
    text = "".join(event.get("content", "") for event in events)
    assert text == "你好，这是假上游"
    assert any(event["type"] == "usage" for event in events)
    assert events[-1]["type"] == "done"

