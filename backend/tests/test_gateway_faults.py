"""模型网关故障路径：用本地替身上游验证 429/500/超时/畸形/空响应与正常链路。

替身只替代上游模型 API；网关、配额、计量、NDJSON 转换、路由全部真实运行。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

RUOPU_ROOT = Path(__file__).resolve().parents[2]
if str(RUOPU_ROOT) not in sys.path:
    sys.path.insert(0, str(RUOPU_ROOT))

from tools.mock_llm.server import start_server  # noqa: E402

from app.core.errors import UpstreamError  # noqa: E402
from app.core.tenant_context import TenantContext, bound  # noqa: E402
from tests.conftest import auth_headers, register_tenant  # noqa: E402


@pytest.fixture()
def mock_upstream():
    server, _thread, base_url = start_server(0)
    try:
        yield base_url
    finally:
        server.shutdown()


def _configure(monkeypatch: pytest.MonkeyPatch, base_url: str) -> None:
    from app.core import db
    from app.core.config import reload_settings

    monkeypatch.setenv("LLM_BASE_URL", f"{base_url}/v1")
    monkeypatch.setenv("LLM_API_KEY", "mock-key")
    monkeypatch.setenv("LLM_MODEL", "mock-model")
    monkeypatch.setenv("LLM_EMBEDDING_MODEL", "mock-embed")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "2")
    reload_settings()
    db.reset_engine()


def _complete(tenant_id: str, content: str) -> dict:
    from app.core import db
    from app.services import model_gateway

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, role="owner")):
            return model_gateway.complete(session, [{"role": "user", "content": content}])


def test_mock_upstream_success_is_deterministic(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-ok.test", tenant_name="FaultOK")

    first = client.post("/api/diagnostics/model/probe", headers=auth_headers(owner)).json()
    second = client.post("/api/diagnostics/model/probe", headers=auth_headers(owner)).json()

    assert first["mode"] == "live"
    assert first["channel"]["kind"] == "platform"
    assert first["sample"].startswith("[mock]")
    # 同一请求内容 → 同一回复（替身确定性）
    assert first["sample"] == second["sample"]
    assert first["usage"]["prompt_tokens"] > 0

    usage = client.get("/api/usage/summary", headers=auth_headers(owner)).json()
    assert usage["tokens_used"] > 0


def test_mock_stream_forwards_all_events(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-stream.test", tenant_name="FaultStream")

    response = client.post(
        "/api/internal/model/stream",
        headers={
            "X-Internal-Token": "test-internal-token",
            "X-Tenant-Id": owner["tenant"]["id"],
        },
        json={"messages": [{"role": "user", "content": "流式测试"}], "agent_key": "default"},
    )
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.strip().splitlines() if line.strip()]
    kinds = [event["type"] for event in events]

    assert kinds[0] == "start"
    assert events[0]["channel"] == "platform"
    assert "delta" in kinds
    assert kinds[-1] == "done"
    text = "".join(event.get("content", "") for event in events)
    assert text.startswith("[mock]")
    assert any(event["type"] == "usage" for event in events)


def test_upstream_429_surfaces_as_upstream_error(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-429.test", tenant_name="Fault429")

    with pytest.raises(UpstreamError) as exc:
        _complete(owner["tenant"]["id"], "限流 [[fault:429]]")
    assert "429" in str(exc.value)


def test_upstream_500_surfaces_as_upstream_error(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-500.test", tenant_name="Fault500")

    with pytest.raises(UpstreamError) as exc:
        _complete(owner["tenant"]["id"], "故障 [[fault:500]]")
    assert "500" in str(exc.value)


def test_upstream_timeout_surfaces_as_unreachable(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-timeout.test", tenant_name="FaultTimeout")

    with pytest.raises(UpstreamError) as exc:
        _complete(owner["tenant"]["id"], "慢响应 [[fault:timeout]]")
    assert "不可达" in str(exc.value)


def test_upstream_empty_choices_yields_empty_reply(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-empty.test", tenant_name="FaultEmpty")

    result = _complete(owner["tenant"]["id"], "空响应 [[fault:empty]]")
    assert result["reply"] == ""


def test_upstream_malformed_body_is_not_silently_accepted(client, mock_upstream, monkeypatch):
    """已知缺口：上游返回非法 JSON 时网关会抛 JSONDecodeError，而不是 UpstreamError。

    这里锁定当前真实行为，避免自测把「崩溃」当成「通过」；修复后应改为断言 502。
    """

    _configure(monkeypatch, mock_upstream)
    owner = register_tenant(client, email="owner@fault-malformed.test", tenant_name="FaultMalformed")

    with pytest.raises(Exception) as exc:
        _complete(owner["tenant"]["id"], "畸形 [[fault:malformed]]")
    assert "JSON" in exc.type.__name__.upper() or "JSON" in str(exc.value).upper()


def test_embeddings_use_mock_and_report_semantic_channel(client, mock_upstream, monkeypatch):
    _configure(monkeypatch, mock_upstream)
    register_tenant(client, email="owner@fault-embed.test", tenant_name="FaultEmbed")

    from app.services import embeddings

    result = embeddings.embed(["报销需要在十五个工作日内提交", "差旅住宿标准"])
    assert result.channel == "semantic", result.reason
    assert result.vectors is not None
    assert len(result.vectors) == 2
    assert all(len(vector) == 64 for vector in result.vectors)
    # 同文本 → 同向量（可复现）
    again = embeddings.embed(["报销需要在十五个工作日内提交"])
    assert again.vectors is not None
    assert again.vectors[0] == result.vectors[0]
