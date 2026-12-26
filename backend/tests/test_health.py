"""骨架阶段冒烟测试：应用可创建、健康检查可访问。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_health_ok() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"]["ok"] is True


def test_meta_exposes_sales_mode() -> None:
    with TestClient(app) as client:
        body = client.get("/api/meta").json()
    assert body["product"] == "Ruopu"
    assert body["sales_mode"] in {"saas", "private"}
