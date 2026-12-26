"""FR-ADM-001..008 验收（每条正常 + 异常）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time

from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="ADM 租户")
    return owner, auth_headers(owner)


def _me(client, headers) -> str:
    return client.get("/api/auth/me", headers=headers).json()["user_id"]


def _totp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1000000:06d}"


# ---------------------------------------------------------------- ADM-001


def test_fr_adm_001_normal(client):
    _owner, headers = _tenant(client, "adm001@acme.test")
    changed = client.post(
        "/api/admin/tenant/lifecycle", headers=headers,
        json={"event": "plan_changed", "note": "升级到企业版"},
    )
    assert changed.status_code == 201, changed.text
    assert changed.json()["to_status"] == "active"
    events = client.get("/api/admin/tenant/lifecycle", headers=headers).json()
    assert [item["event"] for item in events] == ["plan_changed"]
    # 停用后平台立即拦截：这是既有租户停用语义，不是本接口缺陷
    suspended = client.post(
        "/api/admin/tenant/lifecycle", headers=headers,
        json={"event": "suspended", "note": "欠费"},
    )
    assert suspended.status_code == 201
    assert suspended.json()["to_status"] == "suspended"
    blocked = client.get("/api/admin/tenant/lifecycle", headers=headers)
    assert blocked.status_code == 403



def test_fr_adm_001_invalid(client):
    _owner, headers = _tenant(client, "adm001bad@acme.test")
    bad = client.post(
        "/api/admin/tenant/lifecycle", headers=headers, json={"event": "exploded"}
    )
    assert bad.status_code == 422


# ---------------------------------------------------------------- ADM-002



def test_fr_adm_002_normal(client):
    _owner, headers = _tenant(client, "adm002@acme.test")
    me = _me(client, headers)
    created = client.post(
        "/api/admin/departments", headers=headers, json={"name": "法务部"}
    )
    assert created.status_code == 201, created.text
    attrs = client.put(
        f"/api/admin/departments/users/{me}/attributes", headers=headers,
        json={"department": "法务部", "job_level": "P6", "data_level": "confidential"},
    )
    assert attrs.status_code == 200, attrs.text
    assert attrs.json()["data_level"] == "confidential"
    listed = client.get("/api/admin/departments/attributes", headers=headers).json()
    assert listed[0]["department"] == "法务部"



def test_fr_adm_002_invalid(client):
    _owner, headers = _tenant(client, "adm002bad@acme.test")
    me = _me(client, headers)
    client.post("/api/admin/departments", headers=headers, json={"name": "法务部"})
    duplicate = client.post(
        "/api/admin/departments", headers=headers, json={"name": "法务部"}
    )
    assert duplicate.status_code == 409
    bad_level = client.put(
        f"/api/admin/departments/users/{me}/attributes", headers=headers,
        json={"data_level": "cosmic"},
    )
    assert bad_level.status_code == 422


# ---------------------------------------------------------------- ADM-003



def test_fr_adm_003_normal(client):
    _owner, headers = _tenant(client, "adm003@acme.test")
    created = client.post(
        "/api/admin/roles", headers=headers,
        json={"key": "reviewer", "name": "复核员", "permissions": ["document.read", "approval.decide"]},
    )
    assert created.status_code == 201, created.text
    roles = client.get("/api/admin/roles", headers=headers).json()
    assert roles[0]["permissions"] == ["approval.decide", "document.read"]



def test_fr_adm_003_invalid(client):
    _owner, headers = _tenant(client, "adm003bad@acme.test")
    bad_key = client.post(
        "/api/admin/roles", headers=headers, json={"key": "1bad"}
    )
    assert bad_key.status_code == 422


# ---------------------------------------------------------------- ADM-004



def test_fr_adm_004_normal(client, monkeypatch):
    _owner, headers = _tenant(client, "adm004@acme.test")
    me = _me(client, headers)
    monkeypatch.setenv("TEST_IDP_SECRET", "idp-secret")
    monkeypatch.setenv("TEST_MFA_SECRET", "JBSWY3DPEHPK3PXP")
    client.post(
        "/api/admin/idps", headers=headers,
        json={"provider": "acme", "secret_env": "TEST_IDP_SECRET", "mfa_required": True},
    )
    client.post(
        "/api/admin/mfa-factors", headers=headers,
        json={"user_id": me, "secret_env": "TEST_MFA_SECRET", "confirmed": True},
    )
    email = "adm004@acme.test"
    exp = int(time.time()) + 300
    assertion = hmac.new(b"idp-secret", f"{email}:{exp}".encode(), hashlib.sha256).hexdigest()
    first = client.post(
        "/api/auth/sso", headers=headers,
        json={"provider": "acme", "email": email, "exp": exp, "assertion": assertion},
    )
    assert first.status_code == 200, first.text
    assert first.json()["mfa_required"] is True
    challenge = first.json()["challenge"]
    code = _totp("JBSWY3DPEHPK3PXP", int(time.time() // 30))
    verified = client.post(
        "/api/auth/mfa", headers=headers, json={"challenge": challenge, "code": code}
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["access_token"]



def test_fr_adm_004_invalid(client, monkeypatch):
    _owner, headers = _tenant(client, "adm004bad@acme.test")
    monkeypatch.setenv("TEST_IDP_SECRET", "idp-secret")
    client.post(
        "/api/admin/idps", headers=headers,
        json={"provider": "acme", "secret_env": "TEST_IDP_SECRET"},
    )
    exp = int(time.time()) + 300
    bad_signature = client.post(
        "/api/auth/sso", headers=headers,
        json={"provider": "acme", "email": "adm004bad@acme.test", "exp": exp, "assertion": "deadbeef"},
    )
    assert bad_signature.status_code == 401
    expired = client.post(
        "/api/auth/sso", headers=headers,
        json={"provider": "acme", "email": "adm004bad@acme.test",
              "exp": int(time.time()) - 10, "assertion": "x"},
    )
    assert expired.status_code == 401


# ---------------------------------------------------------------- ADM-005



def test_fr_adm_005_normal(client):
    _owner, headers = _tenant(client, "adm005@acme.test")
    created = client.put(
        "/api/admin/config", headers=headers,
        json={"key": "feature.rag", "value": "on", "scope": "feature"},
    )
    assert created.status_code == 200, created.text
    secret = client.put(
        "/api/admin/config", headers=headers,
        json={"key": "smtp.password", "value": "p@ss", "secret": True},
    )
    assert secret.json()["value"] == "******"
    listed = client.get("/api/admin/config", headers=headers).json()
    assert {item["key"] for item in listed} == {"feature.rag", "smtp.password"}



def test_fr_adm_005_invalid(client):
    _owner, headers = _tenant(client, "adm005bad@acme.test")
    bad_scope = client.put(
        "/api/admin/config", headers=headers,
        json={"key": "x", "value": "1", "scope": "global"},
    )
    assert bad_scope.status_code == 422
    empty_key = client.put(
        "/api/admin/config", headers=headers, json={"key": " ", "value": "1"}
    )
    assert empty_key.status_code == 422


# ---------------------------------------------------------------- ADM-006



def test_fr_adm_006_normal(client):
    _owner, headers = _tenant(client, "adm006@acme.test")
    exported = client.get("/api/audit/export.csv", headers=headers)
    assert exported.status_code == 200
    assert "text/csv" in exported.headers["content-type"]
    rows = client.get("/api/audit", headers=headers).json()
    assert any(item["action"] == "audit.export" for item in rows)



def test_fr_adm_006_invalid(client):
    anonymous = client.get("/api/audit/export.csv")
    assert anonymous.status_code == 401


# ---------------------------------------------------------------- ADM-007



def test_fr_adm_007_normal(client):
    _owner, headers = _tenant(client, "adm007@acme.test")
    created = client.post(
        "/api/admin/data-export", headers=headers,
        json={"data_type": "chat", "format": "csv"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "queued"
    listed = client.get("/api/admin/data-export", headers=headers).json()
    assert listed[0]["data_type"] == "chat"



def test_fr_adm_007_invalid(client):
    _owner, headers = _tenant(client, "adm007bad@acme.test")
    bad_type = client.post(
        "/api/admin/data-export", headers=headers, json={"data_type": "secrets"}
    )
    assert bad_type.status_code == 422
    bad_format = client.post(
        "/api/admin/data-export", headers=headers,
        json={"data_type": "audit", "format": "xlsx"},
    )
    assert bad_format.status_code == 422


# ---------------------------------------------------------------- ADM-008



def test_fr_adm_008_normal(client):
    _owner, headers = _tenant(client, "adm008@acme.test")
    info = client.get("/api/admin/system", headers=headers)
    assert info.status_code == 200, info.text
    assert info.json()["app"] == "Ruopu"
    recorded = client.post(
        "/api/admin/system/versions", headers=headers,
        json={"component": "backend", "version": "0.2.0", "note": "例行升级"},
    )
    assert recorded.status_code == 201
    after = client.get("/api/admin/system", headers=headers).json()
    assert after["versions"][0]["version"] == "0.2.0"



def test_fr_adm_008_invalid(client):
    _owner, headers = _tenant(client, "adm008bad@acme.test")
    empty = client.post(
        "/api/admin/system/versions", headers=headers,
        json={"component": "backend", "version": " "},
    )
    assert empty.status_code == 422


# ---------------------------------------------------------------- DEV-001

