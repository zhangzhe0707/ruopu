"""独享实例路由验收：共享池、专属实例、标记独享但未配置时的回落与显式提示。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core.config import reload_settings
from tests.conftest import auth_headers, register_tenant


class _DedicatedRuntime(BaseHTTPRequestHandler):
    """假 runtime：记录被调用的路径，返回固定回合结果。"""

    calls: list[str] = []

    def do_POST(self):  # noqa: N802 - http.server 约定
        type(self).calls.append(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.path.endswith("/sessions"):
            body = {"id": "ses_dedicated"}
        elif self.path.endswith("/turns"):
            body = {
                "reply": "[dedicated] 来自专属实例",
                "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            }
        else:
            body = {}
        payload = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args, **kwargs):  # noqa: D401 - 静音访问日志
        return


@pytest.fixture()
def dedicated_runtime():
    _DedicatedRuntime.calls = []
    server = HTTPServer(("127.0.0.1", 0), _DedicatedRuntime)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield url
    finally:
        server.shutdown()
        server.server_close()


def _apply_runtime_env(monkeypatch, *, shared_url: str, dedicated: dict[str, str]) -> None:
    monkeypatch.setenv("RUNTIME_URL", shared_url)
    monkeypatch.setenv("RUNTIME_DEDICATED_URLS", json.dumps(dedicated))
    reload_settings()


def _chat(client, headers, title: str = "路由") -> str:
    response = client.post("/api/chat/sessions", headers=headers, json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_shared_tenant_uses_shared_pool(client, monkeypatch, dedicated_runtime):
    _apply_runtime_env(monkeypatch, shared_url=dedicated_runtime, dedicated={})
    owner = register_tenant(client, email="dr-shared@test.local", tenant_name="DR-Shared")
    headers = auth_headers(owner)

    tenant = client.get("/api/admin/tenant", headers=headers).json()
    assert tenant["runtime_endpoint"]["source"] == "shared"

    diagnostics = client.get("/api/diagnostics/model", headers=headers).json()
    assert diagnostics["runtime_endpoint"]["source"] == "shared"
    assert diagnostics["runtime_health"]["endpoint"]["source"] == "shared"


def test_dedicated_tenant_with_url_uses_dedicated_runtime(client, monkeypatch, dedicated_runtime):
    owner = register_tenant(client, email="dr-ded@test.local", tenant_name="DR-Dedicated")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]

    # 只改 is_dedicated 标记（写入逻辑本身不动），再用环境变量给出专属地址
    patched = client.patch("/api/admin/tenant", headers=headers, json={"is_dedicated": True})
    assert patched.status_code == 200, patched.text
    _apply_runtime_env(
        monkeypatch,
        shared_url="http://127.0.0.1:1",
        dedicated={tenant_id: dedicated_runtime},
    )

    chat_id = _chat(client, headers)
    body = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "你好", "use_knowledge": False},
    ).json()

    assert body["status"] == "complete"
    assert "[dedicated]" in body["reply"] if "reply" in body else True
    assert body["runtime_endpoint"]["source"] == "dedicated"
    assert "/sessions" in "".join(_DedicatedRuntime.calls)
    assert any(path.endswith("/turns") for path in _DedicatedRuntime.calls)


def test_dedicated_without_url_reports_fallback_explicitly(client, monkeypatch, dedicated_runtime):
    owner = register_tenant(client, email="dr-fb@test.local", tenant_name="DR-Fallback")
    headers = auth_headers(owner)
    tenant_id = owner["tenant"]["id"]
    client.patch("/api/admin/tenant", headers=headers, json={"is_dedicated": True})
    # 共享池可达但没有配专属地址：应回落共享池，并显式说明
    _apply_runtime_env(monkeypatch, shared_url=dedicated_runtime, dedicated={})

    diagnostics = client.get("/api/diagnostics/model", headers=headers).json()
    endpoint = diagnostics["runtime_endpoint"]
    assert endpoint["source"] == "fallback"
    assert "未配置专属实例" in endpoint["note"]
    assert "回落共享池" in endpoint["note"]

    tenant = client.get("/api/admin/tenant", headers=headers).json()
    assert tenant["runtime_endpoint"]["source"] == "fallback"

    chat_id = _chat(client, headers)
    body = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "你好", "use_knowledge": False},
    ).json()
    assert body["runtime_endpoint"]["source"] == "fallback"
    assert "回落共享池" in body["runtime_endpoint"]["note"]
    # 这一轮实际在共享池跑：必须体现在消息的失败/降级原因里，不能让界面以为隔离生效了
    assert "回落共享池" in body["messages"][1]["error"]


def test_invalid_dedicated_config_is_ignored(client, monkeypatch, dedicated_runtime):
    owner = register_tenant(client, email="dr-bad@test.local", tenant_name="DR-Bad")
    headers = auth_headers(owner)
    client.patch("/api/admin/tenant", headers=headers, json={"is_dedicated": True})
    monkeypatch.setenv("RUNTIME_URL", dedicated_runtime)
    monkeypatch.setenv("RUNTIME_DEDICATED_URLS", "{ not json")
    reload_settings()

    diagnostics = client.get("/api/diagnostics/model", headers=headers).json()
    assert diagnostics["runtime_endpoint"]["source"] == "fallback", "配置写坏时按回落处理，不猜地址"
