"""FR-DEV-001..007 验收（每条正常 + 异常）。"""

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


def test_fr_dev_001_normal(client):
    _owner, headers = _tenant(client, "dev001@acme.test")
    issued = client.post("/api/auth/api-keys", headers=headers, json={"name": "集成"})
    assert issued.status_code == 200, issued.text
    key_id = issued.json()["id"]
    assert issued.json()["secret"]
    revoked = client.post(f"/api/auth/api-keys/{key_id}/revoke", headers=headers)
    assert revoked.status_code == 200
    keys = client.get("/api/auth/api-keys", headers=headers).json()
    assert keys[0]["revoked"] is True



def test_fr_dev_001_invalid(client):
    _owner, headers = _tenant(client, "dev001bad@acme.test")
    missing = client.post("/api/auth/api-keys/ak_missing/revoke", headers=headers)
    assert missing.status_code == 404


# ---------------------------------------------------------------- DEV-002



def test_fr_dev_002_normal(client):
    _owner, headers = _tenant(client, "dev002@acme.test")
    created = client.post(
        "/api/developer/sdk", headers=headers,
        json={"name": "ruopu-python", "version": "0.1.0", "checksum": "sha256:abc"},
    )
    assert created.status_code == 201, created.text
    listed = client.get("/api/developer/sdk", headers=headers).json()
    assert listed[0]["version"] == "0.1.0"



def test_fr_dev_002_invalid(client):
    _owner, headers = _tenant(client, "dev002bad@acme.test")
    client.post(
        "/api/developer/sdk", headers=headers,
        json={"name": "ruopu-python", "version": "0.1.0"},
    )
    duplicate = client.post(
        "/api/developer/sdk", headers=headers,
        json={"name": "ruopu-python", "version": "0.1.0"},
    )
    assert duplicate.status_code == 409
    empty = client.post(
        "/api/developer/sdk", headers=headers, json={"name": "x", "version": " "}
    )
    assert empty.status_code == 422


# ---------------------------------------------------------------- DEV-003



def test_fr_dev_003_normal(client):
    _owner, headers = _tenant(client, "dev003@acme.test")
    client.post(
        "/api/skills", headers=headers,
        json={"key": "summarize", "name": "摘要"},
    )
    schema = {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}}
    saved = client.put(
        "/api/skills/summarize/schema", headers=headers, json={"schema": schema}
    )
    assert saved.status_code == 200, saved.text
    listed = client.get("/api/skills/schemas", headers=headers).json()
    assert listed[0]["schema"]["required"] == ["answer"]



def test_fr_dev_003_invalid(client):
    _owner, headers = _tenant(client, "dev003bad@acme.test")
    client.post("/api/skills", headers=headers, json={"key": "summarize", "name": "摘要"})
    empty = client.put(
        "/api/skills/summarize/schema", headers=headers, json={"schema": {}}
    )
    assert empty.status_code == 422
    missing = client.put(
        "/api/skills/ghost/schema", headers=headers, json={"schema": {"type": "object"}}
    )
    assert missing.status_code == 404


# ---------------------------------------------------------------- DEV-004



def test_fr_dev_004_normal(client):
    _owner, headers = _tenant(client, "dev004@acme.test")
    created = client.post(
        "/api/developer/subscriptions", headers=headers,
        json={"key": "ops-hook", "events": ["chat.turn", "workflow.finished"],
              "target_url": "https://example.com/hook", "secret_env": "HOOK_SECRET"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["events"] == ["chat.turn", "workflow.finished"]
    listed = client.get("/api/developer/subscriptions", headers=headers).json()
    assert listed[0]["key"] == "ops-hook"



def test_fr_dev_004_invalid(client):
    _owner, headers = _tenant(client, "dev004bad@acme.test")
    unknown_event = client.post(
        "/api/developer/subscriptions", headers=headers,
        json={"key": "x", "events": ["user.deleted"], "target_url": "https://example.com"},
    )
    assert unknown_event.status_code == 422
    bad_url = client.post(
        "/api/developer/subscriptions", headers=headers,
        json={"key": "y", "events": ["chat.turn"], "target_url": "ftp://example.com"},
    )
    assert bad_url.status_code == 422


# ---------------------------------------------------------------- DEV-005



def test_fr_dev_005_normal(client):
    _owner, headers = _tenant(client, "dev005@acme.test")
    run = client.post(
        "/api/developer/sandbox", headers=headers,
        json={"language": "python", "code": "print(1)"},
    )
    assert run.status_code == 200, run.text
    assert run.json()["executed"] is False
    assert run.json()["status"] == "not_started"
    # 原因必须具体（停用 / 找不到引擎 / 镜像缺失），不能是一句空泛的「失败」
    assert run.json()["reason"].strip()
    listed = client.get("/api/developer/sandbox", headers=headers).json()
    assert listed[0]["status"] == "not_started"



def test_fr_dev_005_invalid(client):
    _owner, headers = _tenant(client, "dev005bad@acme.test")
    empty = client.post(
        "/api/developer/sandbox", headers=headers, json={"code": "  "}
    )
    assert empty.status_code == 422
    bad_lang = client.post(
        "/api/developer/sandbox", headers=headers, json={"language": "ruby", "code": "x"}
    )
    assert bad_lang.status_code == 422


# ---------------------------------------------------------------- DEV-006



def test_fr_dev_006_normal(client):
    _owner, headers = _tenant(client, "dev006@acme.test")
    app = client.post(
        "/api/developer/apps", headers=headers, json={"key": "contract-bot", "name": "合同助手"}
    )
    assert app.status_code == 201, app.text
    released = client.post(
        f"/api/developer/apps/{app.json()['id']}/releases", headers=headers,
        json={"version": "1.0.0", "notes": "首个版本"},
    )
    assert released.status_code == 201
    releases = client.get(
        f"/api/developer/apps/{app.json()['id']}/releases", headers=headers
    ).json()
    assert releases[0]["version"] == "1.0.0"



def test_fr_dev_006_invalid(client):
    _owner, headers = _tenant(client, "dev006bad@acme.test")
    bad_key = client.post(
        "/api/developer/apps", headers=headers, json={"key": "1bad"}
    )
    assert bad_key.status_code == 422
    app = client.post(
        "/api/developer/apps", headers=headers, json={"key": "ok-app"}
    ).json()
    client.post(
        f"/api/developer/apps/{app['id']}/releases", headers=headers, json={"version": "1.0.0"}
    )
    duplicate = client.post(
        f"/api/developer/apps/{app['id']}/releases", headers=headers, json={"version": "1.0.0"}
    )
    assert duplicate.status_code == 409


# ---------------------------------------------------------------- DEV-007



def test_fr_dev_007_normal(client):
    _owner, headers = _tenant(client, "dev007@acme.test")
    me = _me(client, headers)
    created = client.post(
        "/api/developer/accounts", headers=headers,
        json={"user_id": me, "name": "集成开发", "rpm": 120, "daily_tokens": 500000},
    )
    assert created.status_code == 201, created.text
    assert created.json()["rpm"] == 120
    listed = client.get("/api/developer/accounts", headers=headers).json()
    assert listed[0]["daily_tokens"] == 500000



def test_fr_dev_007_invalid(client):
    _owner, headers = _tenant(client, "dev007bad@acme.test")
    me = _me(client, headers)
    bad_rpm = client.post(
        "/api/developer/accounts", headers=headers,
        json={"user_id": me, "rpm": 0},
    )
    assert bad_rpm.status_code == 422
    missing = client.post(
        "/api/developer/accounts", headers=headers,
        json={"user_id": "usr_missing"},
    )
    assert missing.status_code == 404

