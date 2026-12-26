"""全量端到端报告（2026-12-03）五条缺陷的回归。

报告与被测代码的对应关系：
  DEF-01 部门 ACL 永不命中  → test_department_acl_matches_user_attribute
  DEF-02 member 可写熔断    → test_member_cannot_write_breaker_state
  DEF-03 Webhook 无幂等     → test_inbound_webhook_dedupes_same_content / _key
  DEF-04 Webhook 同步嵌入   → test_inbound_webhook_defers_embedding
  DEF-05 下拉空 value       → 前端 cases（web/src/specs/identityAdmin.spec.ts）
"""

from __future__ import annotations

import hashlib
import hmac
import json

from app.services import indexing
from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str, name: str = "E2E4 租户"):
    owner = register_tenant(client, email=email, tenant_name=name)
    return owner, auth_headers(owner)


def _member(client, headers, email: str) -> dict:
    response = client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": email, "role": "member", "display_name": "成员", "password": "Passw0rd!2026"},
    )
    assert response.status_code in (200, 201), response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "Passw0rd!2026"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _inbound_endpoint(client, headers, name: str) -> tuple[str, str, str]:
    source = client.post(
        "/api/data-sources",
        headers=headers,
        json={
            "name": name,
            "kind": "api",
            "owner": "集成组",
            "data_level": "internal",
            "auth_basis": "QA 合成数据",
        },
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    endpoint = client.post(
        f"/api/data-sources/{source_id}/inbound",
        headers=headers,
        json={"field_map": {"title": "title", "content": "content"}, "rate_limit_per_min": 60},
    )
    assert endpoint.status_code == 201, endpoint.text
    return source_id, endpoint.json()["token"], endpoint.json()["secret"]


def _push(client, token: str, secret: str, payload: dict, *, idem_key: str = "") -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "content-type": "application/json",
        "x-signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
    }
    if idem_key:
        headers["idempotency-key"] = idem_key
    response = client.post(f"/api/data-sources/inbound/{token}", content=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- DEF-01

def test_department_acl_matches_user_attribute(client):
    """部门规则必须按用户属性命中；同时证明它没有变成「人人可见」。"""

    owner, headers = _tenant(client, "e4acl@acme.test", "ACL 租户")
    user_id = owner["user"]["id"]
    document = client.post(
        "/api/knowledge/text",
        headers=headers,
        json={"title": "部门专属制度", "content": "DEPTACL-7 只有法务部可以查看这份文件。"},
    )
    assert document.status_code == 200, document.text
    doc_id = document.json()["id"]

    department = "QA-法务部"
    attributes = client.put(
        f"/api/admin/departments/users/{user_id}/attributes",
        headers=headers,
        json={"department": department, "data_level": "secret"},
    )
    assert attributes.status_code == 200, attributes.text
    acl = client.put(
        f"/api/knowledge/documents/{doc_id}/acl",
        headers=headers,
        json={"rules": [{"subject_type": "department", "subject": department, "permission": "read"}]},
    )
    assert acl.status_code == 200, acl.text

    owner_hits = client.post("/api/knowledge/search", headers=headers, json={"query": "DEPTACL-7"}).json()
    assert [hit["document_id"] for hit in owner_hits["hits"]] == [doc_id]
    assert doc_id not in owner_hits["acl_denied"]

    # 同租户、不同部门的成员仍然读不到：修的是匹配逻辑，不是取消 ACL。
    member_headers = _member(client, headers, "e4acl-member@acme.test")
    member_hits = client.post(
        "/api/knowledge/search", headers=member_headers, json={"query": "DEPTACL-7"}
    ).json()
    assert member_hits["hits"] == []
    assert doc_id in member_hits["acl_denied"]


# ---------------------------------------------------------------- DEF-02

def test_member_cannot_write_breaker_state(client):
    """诊断写接口只对 admin 开放；真实上游失败时的自动熔断不受影响。"""

    _, headers = _tenant(client, "e4brk@acme.test", "熔断租户")
    member_headers = _member(client, headers, "e4brk-member@acme.test")
    model_id = "qa-breaker-e4"

    codes = [
        client.post(
            f"/api/diagnostics/model/breakers/{model_id}/fail",
            headers=member_headers,
            json={"error": "QA"},
        ).status_code
        for _ in range(3)
    ]
    assert codes == [403, 403, 403], codes
    listed = client.get("/api/diagnostics/model/breakers", headers=member_headers).json()["breakers"]
    assert all(row["model_id"] != model_id or row["state"] != "open" for row in listed)

    owner_codes = [
        client.post(
            f"/api/diagnostics/model/breakers/{model_id}/fail", headers=headers, json={"error": "QA"}
        ).status_code
        for _ in range(3)
    ]
    assert owner_codes == [200, 200, 200], owner_codes
    row = [
        item
        for item in client.get("/api/diagnostics/model/breakers", headers=headers).json()["breakers"]
        if item["model_id"] == model_id
    ]
    assert row and row[0]["state"] == "open" and row[0]["failures"] == 3


# ---------------------------------------------------------------- DEF-03

def test_inbound_webhook_dedupes_same_content(client):
    """同一内容在时间窗内重发只入库一次，并返回首次的 document_id。"""

    _, headers = _tenant(client, "e4wh@acme.test", "Webhook 租户")
    _, token, secret = _inbound_endpoint(client, headers, "幂等源")
    payload = {"title": "工单 1001", "content": "IDEMP-9 打印机卡纸，需要上门维修"}

    first = _push(client, token, secret, payload)
    second = _push(client, token, secret, payload)

    assert first["document_id"].startswith("doc_")
    assert second["duplicate"] is True
    assert second["document_id"] == first["document_id"]

    listing = client.get("/api/knowledge/documents", headers=headers).json()
    assert [row["id"] for row in listing].count(first["document_id"]) == 1
    assert [row["title"] for row in listing].count("工单 1001") == 1


def test_inbound_webhook_honors_idempotency_key(client):
    """显式 Idempotency-Key 覆盖内容差异：调用方声明「这是同一次推送」。"""

    _, headers = _tenant(client, "e4wh2@acme.test", "Webhook 租户二")
    _, token, secret = _inbound_endpoint(client, headers, "幂等源二")

    first = _push(client, token, secret, {"title": "重试", "content": "第一次尝试"}, idem_key="qa-key-1")
    second = _push(client, token, secret, {"title": "重试", "content": "第二次尝试（内容略有不同）"}, idem_key="qa-key-1")

    assert second["duplicate"] is True
    assert second["document_id"] == first["document_id"]


# ---------------------------------------------------------------- DEF-04

def test_inbound_webhook_defers_embedding(client, monkeypatch):
    """Webhook 只做校验与落库：请求内不嵌入，直接交给后台索引。"""

    submitted: list[str] = []
    monkeypatch.setattr(indexing, "submit", lambda document_id, tenant_id, user_id: submitted.append(document_id))

    _, headers = _tenant(client, "e4wh3@acme.test", "Webhook 租户三")
    _, token, secret = _inbound_endpoint(client, headers, "异步源")
    result = _push(client, token, secret, {"title": "异步入库", "content": "DEFER-3 这条推送不应该在请求里做嵌入"})

    assert result["status"] == "indexing"
    assert submitted == [result["document_id"]]

    detail = client.get(f"/api/knowledge/documents/{result['document_id']}", headers=headers).json()
    assert detail["status"] == "indexing"
    assert detail["index_progress"] == 0.0
