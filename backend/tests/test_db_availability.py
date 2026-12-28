"""数据库不可用闸门：业务请求快速失败，恢复后不再被上一轮挂住的请求占着会话。

背景（2026-12-28 故障复测）：PostgreSQL 被 pause 时 TCP 仍通，`statement_timeout`
与服务端无关、`tcp_user_timeout` 在对方内核照常 ACK 时也不触发。业务请求会一直
挂到客户端 90 秒超时；数据库恢复后，那条请求继续跑完整回合、仍占着会话的
in-flight 锁，紧接着的重试就撞上 409「该会话已有回合在执行」。
"""

from __future__ import annotations

import threading

from app.core import db
from tests.conftest import auth_headers, register_tenant


class _FakeDialect:
    name = "postgresql"


class _FakeEngine:
    dialect = _FakeDialect()


def _chat(client, headers, title: str = "数据库闸门") -> str:
    response = client.post("/api/chat/sessions", headers=headers, json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_business_request_fails_fast_and_does_not_hold_session(client, monkeypatch):
    owner = register_tenant(client, email="dbgate@test.local", tenant_name="DBGate")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    monkeypatch.setattr(db, "get_engine", lambda: _FakeEngine())
    monkeypatch.setattr(db, "is_available", lambda *a, **k: False)

    blocked = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "数据库不可用时的一问", "use_knowledge": False},
    )
    assert blocked.status_code == 503, blocked.text
    assert blocked.json()["error"]["code"] == "database_unavailable"
    assert blocked.headers.get("retry-after") == "3"

    # 闸门拦在业务之前：没有写入用户消息、也没有占住会话的 in-flight 锁
    monkeypatch.setattr(db, "is_available", lambda *a, **k: True)
    ok = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=headers,
        json={"content": "数据库恢复后的一问", "use_knowledge": False},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["turn_status"] == "completed"


def test_health_keeps_its_own_degraded_payload(client, monkeypatch):
    """健康检查不走业务闸门：它自己用 ping 给出 degraded 载荷，供探针/负载均衡识别。"""

    monkeypatch.setattr(db, "ping", lambda *a, **k: False)
    response = client.get("/api/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"]["ok"] is False
    assert "error" not in body


class _BlockingEngine:
    """connect() 会卡在 execute() 上，模拟被冻结的 PostgreSQL。"""

    dialect = _FakeDialect()

    def __init__(self) -> None:
        self.release = threading.Event()
        self.connects = 0
        self._lock = threading.Lock()

    def connect(self):
        engine = self

        class _Conn:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, _statement):
                engine.release.wait(5)

        with self._lock:
            self.connects += 1
        return _Conn()


def test_ping_is_single_flight_and_caches_availability(monkeypatch):
    db.reset_engine()
    fake = _BlockingEngine()
    monkeypatch.setattr(db, "get_engine", lambda: fake)
    try:
        assert db.ping(timeout_seconds=0.05) is False
        assert db.ping(timeout_seconds=0.05) is False
        assert fake.connects == 1, "探针挂住时不应每次重开连接、把连接池占满"

        fake.release.set()
        probe = db._probe
        assert probe is not None and probe.done.wait(2)
        assert db.ping(timeout_seconds=1.0) is True
        assert fake.connects == 2

        # 缓存窗口内直接复用结果，不再探库
        assert db.is_available() is True
        assert fake.connects == 2
    finally:
        fake.release.set()
        db.reset_engine()
