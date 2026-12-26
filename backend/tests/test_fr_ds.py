"""FR-DS-001..010 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from sqlalchemy import create_engine, select, text as sql_text

from app.core import db
from app.models.doc import DocMetadata
from app.services import datasource as ds
from tests.conftest import auth_headers, register_tenant, tenant_session


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="DS 租户")
    return owner, auth_headers(owner)


def _source(client, headers, *, name: str, kind: str = "file", config: dict | None = None,
            data_level: str = "internal", auth_basis: str = "内部数据使用授权"):
    response = client.post(
        "/api/data-sources",
        headers=headers,
        json={
            "name": name,
            "kind": kind,
            "owner": "数据平台组",
            "data_level": data_level,
            "connect_mode": "pull",
            "sync_mode": "manual",
            "auth_basis": auth_basis,
            "config": config or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _write(directory: Path, name: str, text: str) -> None:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- FR-DS-001

def test_fr_ds_001_normal(client):
    _, headers = _tenant(client, "ds001@acme.test")
    row = _source(client, headers, name="合同归档", config={"root": "C:/tmp/contracts"})
    assert row["kind"] == "file"
    assert row["status"] == "active"
    assert row["data_level"] == "internal"

    listing = client.get("/api/data-sources", headers=headers)
    assert listing.status_code == 200, listing.text
    assert [item["name"] for item in listing.json()["items"]] == ["合同归档"]

    detail = client.get(f"/api/data-sources/{row['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["auth_basis"] == "内部数据使用授权"


def test_fr_ds_001_invalid(client):
    _, headers = _tenant(client, "ds001b@acme.test")
    _source(client, headers, name="重复数据源")
    duplicate = client.post(
        "/api/data-sources",
        headers=headers,
        json={"name": "重复数据源", "kind": "file", "auth_basis": "授权"},
    )
    assert duplicate.status_code == 409, duplicate.text

    missing_basis = client.post(
        "/api/data-sources",
        headers=headers,
        json={"name": "无授权依据", "kind": "file", "auth_basis": ""},
    )
    assert missing_basis.status_code == 422, missing_basis.text


# ---------------------------------------------------------------- FR-DS-002

def test_fr_ds_002_normal(client, tmp_path):
    _, headers = _tenant(client, "ds002@acme.test")
    row = _source(client, headers, name="订单库", kind="db")
    dsn_file = tmp_path / "orders.db"
    engine = create_engine(f"sqlite:///{dsn_file.as_posix()}")
    with engine.begin() as connection:
        connection.execute(sql_text("CREATE TABLE orders (id INTEGER PRIMARY KEY, amount REAL)"))
        connection.execute(sql_text("INSERT INTO orders (amount) VALUES (12.5)"))

    saved = client.put(
        f"/api/data-sources/{row['id']}/connector",
        headers=headers,
        json={"kind": "db", "config": {"dsn": f"sqlite:///{dsn_file.as_posix()}", "target": "orders"}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["connector"]["kind"] == "db"

    tested = client.post(f"/api/data-sources/{row['id']}/test", headers=headers)
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert body["ok"] is True
    assert body["category"] == "connect"
    assert "orders" in body["detail"]


def test_fr_ds_002_invalid(client):
    _, headers = _tenant(client, "ds002b@acme.test")
    row = _source(client, headers, name="缺表名的库", kind="db")
    response = client.put(
        f"/api/data-sources/{row['id']}/connector",
        headers=headers,
        json={"kind": "db", "config": {"dsn": "sqlite:///nowhere.db"}},
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------- FR-DS-003

def test_fr_ds_003_normal(client, tmp_path):
    _, headers = _tenant(client, "ds003@acme.test")
    root = tmp_path / "shared"
    _write(root, "a/one.md", "# 一\n内容一")
    _write(root, "b/two.txt", "内容二")
    row = _source(client, headers, name="共享目录", config={"root": str(root)})

    response = client.get(f"/api/data-sources/{row['id']}/browse", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["supported"] is True
    paths = sorted(entry["path"] for entry in body["entries"])
    assert paths == ["a/one.md", "b/two.txt"]
    assert all(entry["fingerprint"] for entry in body["entries"])


def test_fr_ds_003_invalid(client, tmp_path):
    _, headers = _tenant(client, "ds003b@acme.test")
    row = _source(client, headers, name="坏目录", config={"root": str(tmp_path / "missing")})
    response = client.get(f"/api/data-sources/{row['id']}/browse", headers=headers)
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------- FR-DS-004

def test_fr_ds_004_normal(client):
    _, headers = _tenant(client, "ds004@acme.test")
    seeded = client.get("/api/connectors", headers=headers)
    assert seeded.status_code == 200, seeded.text
    kinds = {item["kind"] for item in seeded.json()["items"]}
    assert {"db", "file", "object", "oa", "api", "web"} <= kinds

    created = client.post(
        "/api/connectors",
        headers=headers,
        json={"kind": "sap_erp", "label": "SAP ERP", "transport": "rest", "note": "按接口拉取采购单"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["transport"] == "rest"


def test_fr_ds_004_invalid(client):
    _, headers = _tenant(client, "ds004b@acme.test")
    response = client.post(
        "/api/connectors",
        headers=headers,
        json={"kind": "weird_system", "label": "怪系统", "transport": "carrier-pigeon"},
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------- FR-DS-005

def test_fr_ds_005_normal(client):
    _, headers = _tenant(client, "ds005@acme.test")
    row = _source(client, headers, name="工单推送", kind="api")
    endpoint = client.post(
        f"/api/data-sources/{row['id']}/inbound",
        headers=headers,
        json={"field_map": {"title": "subject", "content": "body"}, "rate_limit_per_min": 30},
    )
    assert endpoint.status_code == 201, endpoint.text
    token = endpoint.json()["token"]
    secret = endpoint.json()["secret"]
    assert token and secret

    body = json.dumps({"subject": "工单 1001", "body": "打印机卡纸，需要上门维修"}).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    received = client.post(
        f"/api/data-sources/inbound/{token}",
        content=body,
        headers={"content-type": "application/json", "x-signature": signature},
    )
    assert received.status_code == 200, received.text
    assert received.json()["accepted"] is True
    assert received.json()["document_id"].startswith("doc_")

    lineage = client.get(f"/api/data-sources/{row['id']}/lineage", headers=headers)
    assert lineage.status_code == 200
    assert any(item["object_key"].startswith("inbound/") for item in lineage.json()["items"])


def test_fr_ds_005_invalid(client):
    _, headers = _tenant(client, "ds005b@acme.test")
    row = _source(client, headers, name="工单推送B", kind="api")
    endpoint = client.post(f"/api/data-sources/{row['id']}/inbound", headers=headers, json={})
    token = endpoint.json()["token"]
    body = json.dumps({"title": "x", "content": "y"}).encode("utf-8")

    bad_signature = client.post(
        f"/api/data-sources/inbound/{token}",
        content=body,
        headers={"content-type": "application/json", "x-signature": "deadbeef"},
    )
    assert bad_signature.status_code == 401, bad_signature.text

    unknown_token = client.post(
        "/api/data-sources/inbound/inb_does_not_exist",
        content=body,
        headers={"content-type": "application/json", "x-signature": "deadbeef"},
    )
    assert unknown_token.status_code == 404, unknown_token.text


# ---------------------------------------------------------------- FR-DS-006

def test_fr_ds_006_normal(client):
    _, headers = _tenant(client, "ds006@acme.test")
    row = _source(client, headers, name="官网公告", kind="web", config={"domains": ["example.test"]})
    page = "<html><head><title>公告</title></head><body><p>本周停机维护时间为周六凌晨。</p></body></html>"
    ds.set_fetcher(lambda url: (200, page))
    try:
        job = client.post(
            f"/api/data-sources/{row['id']}/crawl",
            headers=headers,
            json={"url": "https://example.test/notice", "depth": 1},
        )
    finally:
        ds.set_fetcher(None)
    assert job.status_code == 200, job.text
    body = job.json()
    assert body["status"] == "succeeded"
    assert body["pages"] == 1

    lineage = client.get(f"/api/data-sources/{row['id']}/lineage", headers=headers)
    assert any(item["object_key"].startswith("https://example.test") for item in lineage.json()["items"])


def test_fr_ds_006_invalid(client):
    _, headers = _tenant(client, "ds006b@acme.test")
    row = _source(client, headers, name="官网公告B", kind="web", config={"domains": ["example.test"]})
    response = client.post(
        f"/api/data-sources/{row['id']}/crawl",
        headers=headers,
        json={"url": "https://evil.test/steal", "depth": 1},
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------- FR-DS-007

def test_fr_ds_007_normal(client, tmp_path):
    _, headers = _tenant(client, "ds007@acme.test")
    root = tmp_path / "incremental"
    _write(root, "policy.md", "# 制度\n报销需在 30 天内提交。")
    _write(root, "faq.txt", "常见问题：如何重置密码？")
    row = _source(client, headers, name="制度目录", config={"root": str(root)})

    full = client.post(f"/api/data-sources/{row['id']}/sync", headers=headers, json={"mode": "full"})
    assert full.status_code == 200, full.text
    first = full.json()
    assert first["status"] == "succeeded"
    assert (first["total"], first["succeeded"], first["failed"]) == (2, 2, 0)

    incremental = client.post(
        f"/api/data-sources/{row['id']}/sync", headers=headers, json={"mode": "incremental"}
    )
    assert incremental.status_code == 200, incremental.text
    second = incremental.json()
    assert second["succeeded"] == 0
    assert second["skipped"] == 2


def test_fr_ds_007_invalid(client, tmp_path):
    _, headers = _tenant(client, "ds007b@acme.test")
    root = tmp_path / "disabled"
    _write(root, "a.txt", "内容")
    row = _source(client, headers, name="停用目录", config={"root": str(root)})
    stopped = client.post(f"/api/data-sources/{row['id']}/status", headers=headers, json={"status": "disabled"})
    assert stopped.status_code == 200

    response = client.post(f"/api/data-sources/{row['id']}/sync", headers=headers, json={"mode": "full"})
    assert response.status_code == 409, response.text


# ---------------------------------------------------------------- FR-DS-008

def test_fr_ds_008_normal(client, tmp_path):
    owner, headers = _tenant(client, "ds008@acme.test")
    root = tmp_path / "acl"
    _write(root, "secret.md", "# 机密\n并购谈判底价。")
    row = _source(client, headers, name="并购资料", config={"root": str(root)}, data_level="internal")

    acl = client.post(
        f"/api/data-sources/{row['id']}/acl",
        headers=headers,
        json={"subject_type": "department", "subject": "投资部", "classification": "confidential"},
    )
    assert acl.status_code == 200, acl.text
    assert acl.json()["classification"] == "confidential"

    listing = client.get(f"/api/data-sources/{row['id']}/acl", headers=headers)
    assert [item["subject"] for item in listing.json()["items"]] == ["投资部"]

    sync = client.post(f"/api/data-sources/{row['id']}/sync", headers=headers, json={"mode": "full"})
    assert sync.status_code == 200 and sync.json()["succeeded"] == 1
    lineage = client.get(f"/api/data-sources/{row['id']}/lineage", headers=headers).json()["items"]
    document_id = lineage[0]["document_id"]

    with tenant_session(owner["tenant"]["id"]) as session:
        row_meta = session.scalars(
            select(DocMetadata).where(DocMetadata.document_id == document_id)
        ).first()
        assert row_meta is not None
        assert row_meta.classification == "confidential"


def test_fr_ds_008_invalid(client):
    _, headers = _tenant(client, "ds008b@acme.test")
    row = _source(client, headers, name="降级尝试", data_level="confidential")
    response = client.post(
        f"/api/data-sources/{row['id']}/acl",
        headers=headers,
        json={"subject_type": "role", "subject": "member", "classification": "public"},
    )
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------- FR-DS-009

def test_fr_ds_009_normal(client, tmp_path):
    _, headers = _tenant(client, "ds009@acme.test")
    root = tmp_path / "retry"
    _write(root, "contract.md", "# 合同\n付款周期 60 天。")
    row = _source(client, headers, name="合同增量", config={"root": str(root)})

    def explode(filename: str) -> None:
        raise RuntimeError("磁盘瞬时错误")

    ds.set_ingest_hook(explode)
    try:
        failed = client.post(f"/api/data-sources/{row['id']}/sync", headers=headers, json={"mode": "full"})
    finally:
        ds.set_ingest_hook(None)
    assert failed.status_code == 200
    assert failed.json()["failed"] == 1

    letters = client.get("/api/sync/dead-letters", headers=headers)
    assert letters.status_code == 200, letters.text
    items = letters.json()["items"]
    assert len(items) == 1 and items[0]["status"] == "open"
    letter_id = items[0]["id"]

    replayed = client.post(f"/api/sync/dead-letters/{letter_id}/replay", headers=headers)
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["ok"] is True
    assert replayed.json()["status"] == "replayed"

    again = client.post(f"/api/sync/dead-letters/{letter_id}/replay", headers=headers)
    assert again.status_code == 409, again.text


def test_fr_ds_009_invalid(client):
    _, headers = _tenant(client, "ds009b@acme.test")
    response = client.post("/api/sync/dead-letters/dlq_missing/replay", headers=headers)
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------- FR-DS-010

def test_fr_ds_010_normal(client, tmp_path):
    _, headers = _tenant(client, "ds010@acme.test")
    root = tmp_path / "health"
    _write(root, "sop.md", "# 流程\n工单需在 2 小时内响应。")
    row = _source(client, headers, name="SOP 目录", config={"root": str(root)})

    sync = client.post(f"/api/data-sources/{row['id']}/sync", headers=headers, json={"mode": "full"})
    assert sync.status_code == 200 and sync.json()["succeeded"] == 1

    health = client.get(f"/api/data-sources/{row['id']}/health", headers=headers)
    assert health.status_code == 200, health.text
    body = health.json()
    assert body["status"] == "healthy"
    assert body["last_job"]["status"] == "succeeded"

    lineage = client.get(f"/api/data-sources/{row['id']}/lineage", headers=headers).json()["items"]
    assert lineage and lineage[0]["object_key"] == "sop.md"
    assert set(lineage[0]["fields"]) == {"path", "size_bytes", "modified_at"}


def test_fr_ds_010_invalid(client):
    _, headers = _tenant(client, "ds010b@acme.test")
    response = client.get("/api/data-sources/src_missing/health", headers=headers)
    assert response.status_code == 404, response.text
