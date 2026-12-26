"""沙箱执行契约（离线用例）。

本文件只验证「结果如何被回报与记录」，不验证隔离强度——隔离必须由真实容器证明，
那部分放在 `scripts/sandbox_verify.py` 里对真 Docker 跑（离线用例里 Docker 不可假设）。

为什么坚持离线也要测：沙箱最容易出的问题是「说了假话」——引擎不可用却返回成功、
超时了却当普通失败、日志里的凭据原样回显。这些问题都不需要容器就能测。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core import db
from app.models.admin_dev import SandboxRun
from app.services import sandbox as sandbox_service
from app.services.sandbox import SandboxResult, redact
from tests.conftest import auth_headers, register_tenant, tenant_session


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="SBOX 租户")
    return owner, auth_headers(owner)


def test_disabled_engine_reports_not_executed(client):
    """引擎不可用时必须如实说「没执行」，而不是返回一个空的成功结果。"""

    _owner, headers = _tenant(client, "sbox1@acme.test")
    run = client.post(
        "/api/developer/sandbox",
        headers=headers,
        json={"language": "python", "code": "print(1)"},
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["executed"] is False
    assert body["status"] == "not_started"
    assert body["stdout"] == ""
    assert "停用" in body["reason"] or "不可用" in body["reason"] or "未找到" in body["reason"]


def test_executed_result_is_persisted_and_returned(client, monkeypatch):
    """执行成功时：输出回传、记录落库、审计留痕。"""

    _owner, headers = _tenant(client, "sbox2@acme.test")
    fake = SandboxResult(
        language="python",
        executed=True,
        status="executed",
        ok=True,
        stdout="2\n",
        stderr="",
        exit_code=0,
        duration_ms=42,
        image="ruopu-sandbox:0.1.0",
        executor="docker",
    )
    monkeypatch.setattr(sandbox_service, "execute", lambda language, code, **kw: fake)

    run = client.post(
        "/api/developer/sandbox",
        headers=headers,
        json={"language": "python", "code": "print(1+1)"},
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["executed"] is True
    assert body["status"] == "executed"
    assert body["stdout"] == "2\n"
    assert body["exit_code"] == 0

    listed = client.get("/api/developer/sandbox", headers=headers).json()
    assert listed[0]["id"] == body["id"]
    assert listed[0]["executed"] is True
    assert listed[0]["status"] == "executed"

    audit = client.get("/api/audit", headers=headers, params={"action": "sandbox.run"}).json()
    rows = audit if isinstance(audit, list) else audit.get("items", [])
    assert any(row.get("action") == "sandbox.run" for row in rows)


def test_timeout_is_reported_as_timeout_not_failure(client, monkeypatch):
    """超时必须单独成一种状态：把它混进「脚本报错」会掩盖资源问题。"""

    _owner, headers = _tenant(client, "sbox3@acme.test")
    fake = SandboxResult(
        language="python",
        executed=True,
        status="timeout",
        ok=False,
        timed_out=True,
        exit_code=-1,
        duration_ms=10_000,
        reason="脚本执行超时（10 秒）已强制终止",
        image="ruopu-sandbox:0.1.0",
        executor="docker",
    )
    monkeypatch.setattr(sandbox_service, "execute", lambda language, code, **kw: fake)

    body = client.post(
        "/api/developer/sandbox",
        headers=headers,
        json={"language": "python", "code": "while True: pass"},
    ).json()
    assert body["status"] == "timeout"
    assert body["timed_out"] is True
    assert "超时" in body["reason"]


def test_redact_masks_common_credentials():
    text = (
        "key=sk-abcdefgh12345678\n"
        "Authorization: Bearer abcdefgh12345678\n"
        "password=hunter2000\n"
        "token: 0123456789abcdef\n"
        "普通日志：共 3 条记录\n"
    )
    cleaned, hits = redact(text)
    assert "sk-abcdefgh12345678" not in cleaned
    assert "abcdefgh12345678" not in cleaned
    assert "hunter2000" not in cleaned
    assert "0123456789abcdef" not in cleaned
    assert "普通日志：共 3 条记录" in cleaned
    assert hits >= 4


def test_status_exposes_isolation_parameters(client):
    """界面要能回答「隔离到什么程度」，而不是只说「已启用」。"""

    _owner, headers = _tenant(client, "sbox4@acme.test")
    body = client.get("/api/developer/sandbox/status", headers=headers).json()
    assert body["executor"] in {"auto", "docker", "none"}
    assert body["image"]
    assert isinstance(body["available"], bool)
    assert "python" in body["languages"]
    isolation = body["isolation"]
    assert isolation["network"] == "none"
    assert "read-only" in isolation["rootfs"]
    assert "非 root" in isolation["user"]


def test_invalid_requests_are_rejected(client):
    _owner, headers = _tenant(client, "sbox5@acme.test")
    empty = client.post("/api/developer/sandbox", headers=headers, json={"code": "   "})
    assert empty.status_code == 422
    bad_lang = client.post(
        "/api/developer/sandbox", headers=headers, json={"language": "bash", "code": "echo hi"}
    )
    assert bad_lang.status_code == 422


def test_purge_removes_expired_runs(client):
    """沙箱记录含用户代码片段，过期必须清掉。"""

    owner, _headers = _tenant(client, "sbox6@acme.test")
    tenant_id = owner["tenant"]["id"]
    old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)

    # 开启行级安全后，不带租户上下文的写入会被策略拒绝（新行没有 app.tenant_id）。
    # 用租户作用域写、再以同一作用域核对，既能在 PG+RLS 下跑，也顺带证明 RLS 放行本租户。
    with tenant_session(tenant_id) as session:
        fresh = SandboxRun(
            id="sbx_fresh",
            tenant_id=tenant_id,
            language="python",
            code_excerpt="print(1)",
            status="executed",
            executed=True,
        )
        stale = SandboxRun(
            id="sbx_stale",
            tenant_id=tenant_id,
            language="python",
            code_excerpt="print(2)",
            status="executed",
            executed=True,
        )
        session.add_all([fresh, stale])
        session.flush()
        stale.created_at = old
        session.flush()

    with db.session_scope() as session:
        purged = sandbox_service.purge_expired(session, days=7)
    assert purged >= 1

    with tenant_session(tenant_id) as session:
        assert session.get(SandboxRun, "sbx_stale") is None
        assert session.get(SandboxRun, "sbx_fresh") is not None
