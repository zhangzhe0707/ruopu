"""端到端测试（2026-12-02 第二轮）四条缺陷的回归：DEF-03 / DEF-04 / DEF-06。

DEF-09 是纯前端竞态，用例在 `web/src/specs/LSearchInput.spec.ts`。

这三条都从「外部可观察行为」断言：越权就是 403，审计就是能查到行，
坏文件就是 422——不看实现里有没有某个函数。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.core.config import reload_settings
from tests.conftest import auth_headers, register_tenant

MEMBER_PASSWORD = "Member-Pass-2026"


def _add_member(client, headers: dict, email: str) -> dict:
    created = client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": email, "role": "member", "password": MEMBER_PASSWORD},
    )
    assert created.status_code == 200, created.text
    logged_in = client.post("/api/auth/login", json={"email": email, "password": MEMBER_PASSWORD})
    assert logged_in.status_code == 200, logged_in.text
    return {"Authorization": f"Bearer {logged_in.json()['access_token']}"}


# ---------------------------------------------------------------- DEF-04
def test_audit_list_and_export_require_admin(client):
    owner = register_tenant(client, email="audit-guard@acme.test", tenant_name="AUDITGUARD")
    owner_headers = auth_headers(owner)
    member_headers = _add_member(client, owner_headers, "audit-member@acme.test")

    # 成员：列表与导出一律拒绝。只挡导出、放开列表等于换个入口照样取走。
    for path in ("/api/audit", "/api/audit/export.csv"):
        blocked = client.get(path, headers=member_headers)
        assert blocked.status_code == 403, f"{path} 应对成员返回 403，实际 {blocked.status_code}"

    # 管理员：两者都可用，且导出的是同一条口令下的数据
    rows = client.get("/api/audit", headers=owner_headers)
    assert rows.status_code == 200, rows.text
    exported = client.get("/api/audit/export.csv", headers=owner_headers)
    assert exported.status_code == 200, exported.text
    assert exported.text.lstrip("\ufeff").startswith("时间,操作者,动作,对象,结果,详情")


def test_audit_export_rejects_member_even_with_query(client):
    owner = register_tenant(client, email="audit-guard2@acme.test", tenant_name="AUDITGUARD2")
    owner_headers = auth_headers(owner)
    member_headers = _add_member(client, owner_headers, "audit-member2@acme.test")
    # 带筛选参数同样不能绕过
    blocked = client.get("/api/audit/export.csv", headers=member_headers, params={"q": "auth.login"})
    assert blocked.status_code == 403, blocked.text


# ---------------------------------------------------------------- DEF-03
def test_unknown_account_failures_land_in_private_audit(private_client):
    boot = private_client.post(
        "/api/auth/bootstrap",
        json={
            "email": "owner@corp.test",
            "password": "Passw0rd!2026",
            "display_name": "管理员",
            "tenant_name": "单租户",
        },
    )
    assert boot.status_code == 200, boot.text
    owner_headers = {"Authorization": f"Bearer {boot.json()['access_token']}"}

    ghost = "ghost-user@nowhere.test"
    for _ in range(3):
        attempt = private_client.post("/api/auth/login", json={"email": ghost, "password": "wrong-pass-1"})
        assert attempt.status_code == 401, attempt.text

    rows = private_client.get("/api/audit", headers=owner_headers, params={"q": ghost}).json()
    failures = [row for row in rows if row["action"] == "auth.login" and row["status"] == "failed"]
    assert len(failures) == 3, rows
    # 审计详情以 JSON 文本落库，接口原样返回
    detail = json.loads(failures[0]["detail"]) if isinstance(failures[0]["detail"], str) else failures[0]["detail"]
    assert detail["reason"] == "账号不存在"
    # 来源地址必须落进详情：只记「谁被尝试」而不记「从哪来」，撞库仍然复盘不了
    assert detail.get("source_ip"), detail
    assert MEMBER_PASSWORD not in str(failures)


def test_unknown_account_failures_stay_out_of_tenant_audit_in_saas(client):
    """多租户下无法判断归属：宁可不记进某个租户审计，也不要把 A 的尝试写进 B。"""

    owner = register_tenant(client, email="saas-log@acme.test", tenant_name="SAASLOG")
    headers = auth_headers(owner)
    for _ in range(2):
        client.post("/api/auth/login", json={"email": "ghost@nowhere.test", "password": "wrong-pass-1"})
    rows = client.get("/api/audit", headers=headers, params={"q": "ghost@nowhere.test"}).json()
    assert rows == []


def test_private_audit_anchor_works_with_legacy_tenants(private_client, monkeypatch):
    """从 SaaS 转私有化的库里历史租户还在，「只有一个租户」的猜测不成立。

    这时必须靠 PRIVATE_OWNER_EMAIL 这个锚点定位归属租户——线上实测就是
    8 个租户的库，单租户回退逻辑一条都记不进去。
    """

    from app.core import db
    from app.core.config import reload_settings
    from app.core.security import new_id
    from app.core.tenant_context import system_scope
    from app.models.tenant import Tenant

    boot = private_client.post(
        "/api/auth/bootstrap",
        json={
            "email": "owner@corp.test",
            "password": "Passw0rd!2026",
            "display_name": "管理员",
            "tenant_name": "归属租户",
        },
    )
    assert boot.status_code == 200, boot.text
    headers = {"Authorization": f"Bearer {boot.json()['access_token']}"}

    with db.session_scope() as session:
        with system_scope(session, "test_legacy_tenant"):
            session.add(Tenant(id=new_id("ten"), slug="legacy", name="历史租户"))
            session.commit()

    monkeypatch.setenv("PRIVATE_OWNER_EMAIL", "owner@corp.test")
    reload_settings()

    ghost = "legacy-ghost@nowhere.test"
    for _ in range(2):
        private_client.post("/api/auth/login", json={"email": ghost, "password": "wrong-pass-1"})

    rows = private_client.get("/api/audit", headers=headers, params={"q": ghost}).json()
    failures = [row for row in rows if row["action"] == "auth.login" and row["status"] == "failed"]
    assert len(failures) == 2, rows


def test_platform_operator_can_review_login_attempts(client, monkeypatch):
    """SaaS 下未注册邮箱的尝试进不了租户审计，必须有一个跨租户的只读出口。"""

    from app.services import login_guard

    owner = register_tenant(client, email="attempts@acme.test", tenant_name="ATTEMPTS")
    for _ in range(2):
        client.post("/api/auth/login", json={"email": "ghost@nowhere.test", "password": "wrong-pass-1"})

    # 租户管理员看不到这条跨租户清单
    denied = client.get("/api/ops/login-attempts", headers=auth_headers(owner))
    assert denied.status_code == 403, denied.text

    monkeypatch.setenv("PLATFORM_OPERATOR_EMAIL", "ops@ruopu.internal")
    monkeypatch.setenv("PLATFORM_OPERATOR_PASSWORD", "OpsPassw0rd!2026")
    reload_settings()
    from app.main import create_app

    with TestClient(create_app()) as ops:
        login = ops.post(
            "/api/auth/login",
            json={"email": "ops@ruopu.internal", "password": "OpsPassw0rd!2026"},
        )
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        rows = ops.get("/api/ops/login-attempts", headers=headers, params={"limit": 50}).json()

    subject = login_guard.account_subject("ghost@nowhere.test")
    matched = [row for row in rows if row["scope"] == "account" and row["subject"] == subject]
    assert matched, rows
    assert matched[0]["failures"] >= 2
    # 只给指纹，不给明文邮箱
    assert "ghost@nowhere.test" not in json.dumps(rows)


# ---------------------------------------------------------------- DEF-06
def test_corrupt_office_files_are_client_errors_not_500(client):
    owner = register_tenant(client, email="fake-doc@acme.test", tenant_name="FAKEDOC")
    headers = auth_headers(owner)
    before = len(client.get("/api/knowledge/documents", headers=headers).json())

    for filename in ("fake.docx", "fake.xlsx", "fake.pptx"):
        response = client.post(
            "/api/knowledge/documents",
            headers=headers,
            files={"file": (filename, b"not-a-zip", "application/octet-stream")},
            data={"title": filename},
        )
        assert response.status_code == 422, f"{filename} 应返回 422，实际 {response.status_code}: {response.text}"
        body = response.json()
        assert body["error"]["code"] == "unsupported_document", body

    # 解析失败不应留下半成品文档
    after = len(client.get("/api/knowledge/documents", headers=headers).json())
    assert after == before


def test_corrupt_docx_is_not_treated_as_scan_even_with_ocr_fallback(client):
    """OCR 兜底只对「可渲染成页面的 PDF」成立；损坏的 docx 勾开关也必须 422。"""

    from app.services import doc as doc_service

    owner = register_tenant(client, email="fake-ocr@acme.test", tenant_name="FAKEOCR")
    headers = auth_headers(owner)
    doc_service.set_ocr_provider(doc_service.FakeOcr())
    try:
        response = client.post(
            "/api/knowledge/documents",
            headers=headers,
            files={"file": ("fake.docx", b"not-a-zip", "application/octet-stream")},
            data={"ocr_fallback": "true"},
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "unsupported_document"
    finally:
        doc_service.set_ocr_provider(doc_service.NullOcr())
    assert client.get("/api/knowledge/documents", headers=headers).json() == []
