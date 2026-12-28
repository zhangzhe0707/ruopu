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


def _reset_availability() -> None:
    with db._availability_lock:
        db._availability["ok"] = True
        db._availability["at"] = 0.0


def test_success_cache_never_authorizes_state_changing_requests(client, monkeypatch):
    """成功探活在 1 秒缓存窗口内：读请求可复用，写请求必须实时探活。

    2026-12-28 复测 P1：健康检查成功后 0.265 秒暂停数据库，再直接发消息——
    旧实现复用成功缓存穿过闸门，挂到客户端 90 秒超时，恢复后旧请求跑完并
    占着 in-flight 锁，紧接着的重试撞 409。
    """

    owner = register_tenant(client, email="dbgate-window@test.local", tenant_name="DBGateWindow")
    headers = auth_headers(owner)
    chat_id = _chat(client, headers)

    monkeypatch.setattr(db, "get_engine", lambda: _FakeEngine())
    db._record_availability(True)  # 刚刚探活成功，成功结果仍在缓存窗口内
    monkeypatch.setattr(db, "ping", lambda *a, **k: False)  # 但数据库已被冻结
    try:
        blocked = client.post(
            f"/api/chat/sessions/{chat_id}/messages",
            headers=headers,
            json={"content": "缓存窗口内的一问", "use_knowledge": False},
        )
        assert blocked.status_code == 503, blocked.text
        assert blocked.json()["error"]["code"] == "database_unavailable"
        assert blocked.headers.get("retry-after") == "3"

        # 读请求仍可复用成功缓存（不是每个 GET 都探库）
        db._record_availability(True)
        listed = client.get("/api/chat/sessions", headers=headers)
        assert listed.status_code == 200, listed.text

        # 数据库恢复：同一会话可以直接对话，没有残留 in-flight 锁；
        # 冻结期间被拦下的那条消息也没有落库
        monkeypatch.setattr(db, "ping", lambda *a, **k: True)
        ok = client.post(
            f"/api/chat/sessions/{chat_id}/messages",
            headers=headers,
            json={"content": "恢复后的一问", "use_knowledge": False},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["turn_status"] == "completed"
        detail = client.get(f"/api/chat/sessions/{chat_id}", headers=headers).json()
        contents = [m["content"] for m in detail["messages"] if m["role"] == "user"]
        assert contents == ["恢复后的一问"]
    finally:
        _reset_availability()


def test_fresh_probe_ignores_positive_cache(monkeypatch):
    _reset_availability()
    db._record_availability(True)
    calls: list[int] = []
    monkeypatch.setattr(db, "ping", lambda *a, **k: calls.append(1) or False)
    try:
        assert db.is_available() is True  # 读请求：复用 1 秒内的成功结果
        assert calls == []
        assert db.is_available(fresh=True) is False  # 写请求：实时探活，不看缓存
        assert calls == [1]
    finally:
        _reset_availability()


def test_failure_is_not_cached_so_recovery_is_immediate(monkeypatch):
    """失败结果不缓存：数据库恢复后第一个请求必须重新探活并成功，不能先吃一个 503。"""

    _reset_availability()
    db._record_availability(False)
    calls: list[int] = []
    monkeypatch.setattr(db, "ping", lambda *a, **k: calls.append(1) or True)
    try:
        assert db.is_available() is True
        assert calls == [1], "失败缓存不得拦住恢复后的第一个请求"
        assert db.is_available(fresh=True) is True
        assert calls == [1, 1]
    finally:
        _reset_availability()


class _FlakyEngine:
    """第一次连接快速失败（数据库刚重启），第二次成功。"""

    dialect = _FakeDialect()

    def __init__(self) -> None:
        self.calls = 0

    def connect(self):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("connection refused")
        engine = self

        class _Conn:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, _statement):
                return None

        return _Conn()


def test_ping_retries_once_after_fast_failure(monkeypatch):
    """探针快速失败（连接被断开）时在预算内再试一轮；挂住则不重试。"""

    db.reset_engine()
    fake = _FlakyEngine()
    monkeypatch.setattr(db, "get_engine", lambda: fake)
    try:
        assert db.ping(timeout_seconds=1.0) is True
        assert fake.calls == 2
    finally:
        db.reset_engine()
