"""FR-DOC-001..012 验收：每条一个正常用例 + 一个异常用例。"""

from __future__ import annotations

import io

from app.services import doc as doc_service
from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="DOC 租户")
    return owner, auth_headers(owner)


def _text(client, headers, title: str, content: str) -> dict:
    response = client.post("/api/knowledge/text", headers=headers, json={"title": title, "content": content})
    assert response.status_code == 200, response.text
    return response.json()


def _upload(client, headers, filename: str, data: bytes, mime: str = "application/octet-stream"):
    return client.post(
        "/api/knowledge/documents",
        headers=headers,
        files={"file": (filename, data, mime)},
        data={"title": filename, "visibility": "tenant"},
    )


def _xlsx(rows: list[list[str]], merge: str = "") -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "预算"
    for row in rows:
        sheet.append(row)
    if merge:
        sheet.merge_cells(merge)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _audit(client, headers, keyword: str) -> list[str]:
    body = client.get("/api/audit", headers=headers, params={"q": keyword}).json()
    rows = body["items"] if isinstance(body, dict) else body
    return [row.get("action", "") for row in rows]


# ---------------------------------------------------------------- DOC-001
def test_fr_doc_001_normal(client):
    _, headers = _tenant(client, "doc001@acme.test")
    parsers = client.get("/api/knowledge/parsers", headers=headers).json()
    extensions = {row["extension"] for row in parsers}
    assert {"md", "txt", "html", "pdf", "docx", "xlsx", "pptx"} <= extensions
    updated = client.post("/api/knowledge/parsers", headers=headers, json={"extension": "html", "priority": 120})
    assert updated.status_code == 200, updated.text
    assert updated.json()["priority"] == 120
    assert "doc.parser.update" in _audit(client, headers, "doc.parser.update")


def test_fr_doc_001_invalid(client):
    _, headers = _tenant(client, "doc001b@acme.test")
    bad = client.post("/api/knowledge/parsers", headers=headers, json={"extension": "exe"})
    assert bad.status_code == 422, bad.text
    disabled = client.post("/api/knowledge/parsers", headers=headers, json={"extension": "md", "status": "disabled"})
    assert disabled.status_code == 422, disabled.text


# ---------------------------------------------------------------- DOC-002
def test_fr_doc_002_normal(client):
    _, headers = _tenant(client, "doc002@acme.test")
    document = _text(client, headers, "结构文档", "# 总则\n\n适用范围包括所有部门。\n\n- 第一条\n- 第二条")
    blocks = client.get(f"/api/knowledge/documents/{document['id']}/blocks", headers=headers).json()
    kinds = {row["kind"] for row in blocks}
    assert "heading" in kinds and "list" in kinds and "paragraph" in kinds
    heading = next(row for row in blocks if row["kind"] == "heading")
    assert heading["level"] == 1 and heading["text"] == "总则"
    assert "doc.parse" in _audit(client, headers, "doc.parse")


def test_fr_doc_002_invalid(client):
    _, headers = _tenant(client, "doc002b@acme.test")
    missing = client.get("/api/knowledge/documents/doc_missing/blocks", headers=headers)
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- DOC-003
def test_fr_doc_003_normal(client):
    _, headers = _tenant(client, "doc003@acme.test")
    document = _text(client, headers, "扫描件", "占位内容")
    doc_service.set_ocr_provider(doc_service.FakeOcr())
    try:
        result = client.post(f"/api/knowledge/documents/{document['id']}/ocr", headers=headers)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["provider"] == "fake" and body["pages"]
        assert body["pages"][0]["confidence"] > 0
    finally:
        doc_service.set_ocr_provider(doc_service.NullOcr())
    assert "doc.ocr.run" in _audit(client, headers, "doc.ocr.run")


def test_fr_doc_003_invalid(client):
    _, headers = _tenant(client, "doc003b@acme.test")
    document = _text(client, headers, "无引擎扫描件", "占位内容")
    result = client.post(f"/api/knowledge/documents/{document['id']}/ocr", headers=headers)
    assert result.status_code == 422, result.text
    assert "OCR" in result.text or "未安装" in result.text
    failures = client.get("/api/knowledge/failures", headers=headers).json()
    assert any(row["stage"] == "ocr" for row in failures)


def test_fr_doc_003_scanned_fallback_normal(client):
    """扫描件全链路：默认拒绝；显式开启后先入库、再识别、最后可检索。"""

    from tests.test_knowledge import _pdf_bytes

    _, headers = _tenant(client, "doc003c@acme.test")
    data = _pdf_bytes(None)  # 无文本层的位图 PDF，即扫描件

    rejected = _upload(client, headers, "scan.pdf", data, "application/pdf")
    assert rejected.status_code == 422, rejected.text

    doc_service.set_ocr_provider(doc_service.FakeOcr())
    try:
        created = client.post(
            "/api/knowledge/documents",
            headers=headers,
            files={"file": ("scan.pdf", data, "application/pdf")},
            data={"visibility": "tenant", "ocr_fallback": "true"},
        )
        assert created.status_code in {200, 201}, created.text
        document = created.json()
        assert document["status"] == "needs_ocr"
        assert document["chunk_count"] == 0

        result = client.post(f"/api/knowledge/documents/{document['id']}/ocr", headers=headers)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["provider"] == "fake"
        assert body["indexed_chunks"] >= 1

        detail = client.get(f"/api/knowledge/documents/{document['id']}", headers=headers).json()
        assert detail["status"] == "ready"
        assert detail["chunk_count"] >= 1
    finally:
        doc_service.set_ocr_provider(doc_service.NullOcr())


def test_fr_doc_003_scanned_fallback_invalid(client):
    """开启开关也不能绕过「引擎不可用」：null 提供方下仍必须 422。"""

    from tests.test_knowledge import _pdf_bytes

    _, headers = _tenant(client, "doc003d@acme.test")
    doc_service.set_ocr_provider(doc_service.NullOcr())
    created = client.post(
        "/api/knowledge/documents",
        headers=headers,
        files={"file": ("scan.pdf", _pdf_bytes(None), "application/pdf")},
        data={"visibility": "tenant", "ocr_fallback": "true"},
    )
    assert created.status_code == 422, created.text


# ---------------------------------------------------------------- DOC-004
def test_fr_doc_004_normal(client):
    _, headers = _tenant(client, "doc004@acme.test")
    data = _xlsx([["部门", "预算"], ["研发", "120"], ["市场", "80"]], merge="A1:B1")
    document = _upload(client, headers, "budget.xlsx", data).json()
    tables = client.get(f"/api/knowledge/documents/{document['id']}/tables", headers=headers).json()
    assert tables and tables[0]["rows"] == 3 and tables[0]["cols"] == 2
    assert tables[0]["cells"][0][0] == "部门"
    assert tables[0]["merged"] and tables[0]["merged"][0]["range"] == "A1:B1"
    assert "doc.layout.extract" in _audit(client, headers, "doc.layout.extract")


def test_fr_doc_004_invalid(client):
    _, headers = _tenant(client, "doc004b@acme.test")
    missing = client.get("/api/knowledge/documents/doc_missing/tables", headers=headers)
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- DOC-005
def test_fr_doc_005_normal(client):
    _, headers = _tenant(client, "doc005@acme.test")
    document = _text(client, headers, "元数据文档", "# 第一章\n\n正文一。\n\n# 第二章\n\n正文二。")
    meta = client.get(f"/api/knowledge/documents/{document['id']}/metadata", headers=headers).json()
    assert meta["section_count"] == 2
    assert meta["title"]
    assert meta["classification"] == "internal"
    assert "doc.metadata.extract" in _audit(client, headers, "doc.metadata.extract")


def test_fr_doc_005_invalid(client):
    _, headers = _tenant(client, "doc005b@acme.test")
    missing = client.get("/api/knowledge/documents/doc_missing/metadata", headers=headers)
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- DOC-006
def test_fr_doc_006_normal(client):
    _, headers = _tenant(client, "doc006@acme.test")
    files = [
        ("files", ("a.md", "# 甲\n\n内容甲".encode("utf-8"), "text/markdown")),
        ("files", ("b.txt", "内容乙".encode("utf-8"), "text/plain")),
    ]
    created = client.post("/api/knowledge/import-jobs", headers=headers, files=files, data={"visibility": "tenant"})
    assert created.status_code == 200, created.text
    job = created.json()
    assert job["total"] == 2 and job["succeeded"] == 2 and job["progress"] == 100
    fetched = client.get(f"/api/knowledge/import-jobs/{job['id']}", headers=headers).json()
    assert fetched["status"] == "completed"
    assert "doc.import.start" in _audit(client, headers, "doc.import.start")


def test_fr_doc_006_invalid(client):
    _, headers = _tenant(client, "doc006b@acme.test")
    empty = client.post("/api/knowledge/import-jobs", headers=headers, files=[])
    assert empty.status_code == 422, empty.text
    missing = client.post("/api/knowledge/import-jobs/imp_missing/cancel", headers=headers)
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- DOC-007
def test_fr_doc_007_normal(client):
    _, headers = _tenant(client, "doc007@acme.test")
    first = _text(client, headers, "重复甲", "同一份制度内容，用于验证精确去重。")
    second = _text(client, headers, "重复乙", "同一份制度内容，用于验证精确去重。")
    groups = client.get("/api/knowledge/documents/duplicates", headers=headers).json()
    assert groups, "应识别出重复组"
    ids = {row["id"] for group in groups for row in group["documents"]}
    assert {first["id"], second["id"]} <= ids
    resolved = client.post(
        f"/api/knowledge/documents/{second['id']}/duplicates", headers=headers, json={"action": "ignore", "keep_id": first["id"]}
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["dup_status"] == "ignored"
    assert "doc.dedupe.resolve" in _audit(client, headers, "doc.dedupe.resolve")


def test_fr_doc_007_invalid(client):
    _, headers = _tenant(client, "doc007b@acme.test")
    document = _text(client, headers, "单份文档", "没有重复的内容。")
    bad_action = client.post(
        f"/api/knowledge/documents/{document['id']}/duplicates", headers=headers, json={"action": "delete"}
    )
    assert bad_action.status_code == 422, bad_action.text
    missing = client.post("/api/knowledge/documents/doc_missing/duplicates", headers=headers, json={"action": "keep"})
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- DOC-008
def test_fr_doc_008_normal(client):
    _, headers = _tenant(client, "doc008@acme.test")
    document = _text(client, headers, "版本文档", "第一版内容，包含制度条款。")
    versions = client.get(f"/api/knowledge/documents/{document['id']}/versions", headers=headers).json()
    assert versions and versions[0]["version"] == 1 and versions[0]["is_active"] is True
    created = client.post(f"/api/knowledge/documents/{document['id']}/versions", headers=headers, json={"note": "修订一版"})
    assert created.status_code == 200, created.text
    assert created.json()["version"] == 2 and created.json()["is_active"] is True
    activated = client.post(f"/api/knowledge/documents/{document['id']}/versions/1/activate", headers=headers)
    assert activated.status_code == 200, activated.text
    assert activated.json()["active_version"] == 1 and activated.json()["chunks"] >= 1
    assert "doc.version.create" in _audit(client, headers, "doc.version.create")


def test_fr_doc_008_invalid(client):
    _, headers = _tenant(client, "doc008b@acme.test")
    document = _text(client, headers, "版本边界", "内容")
    missing = client.post(f"/api/knowledge/documents/{document['id']}/versions/99/activate", headers=headers)
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- DOC-009
def test_fr_doc_009_normal(client):
    _, headers = _tenant(client, "doc009@acme.test")
    document = _text(client, headers, "质量文档", "# 标题\n\n正文内容足够长，用于计算完整度与表格还原度。")
    quality = client.get(f"/api/knowledge/documents/{document['id']}/quality", headers=headers).json()
    assert 0 <= quality["score"] <= 1
    assert quality["completeness"] > 0
    corrected = client.patch(
        f"/api/knowledge/documents/{document['id']}/quality", headers=headers, json={"score": 0.9, "note": "人工复核"}
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["score"] == 0.9 and corrected.json()["note"] == "人工复核"
    assert "doc.quality.correct" in _audit(client, headers, "doc.quality.correct")


def test_fr_doc_009_invalid(client):
    _, headers = _tenant(client, "doc009b@acme.test")
    document = _text(client, headers, "质量边界", "内容")
    bad = client.patch(f"/api/knowledge/documents/{document['id']}/quality", headers=headers, json={"score": 1.5})
    assert bad.status_code == 422, bad.text


# ---------------------------------------------------------------- DOC-010
def test_fr_doc_010_normal(client):
    _, headers = _tenant(client, "doc010@acme.test")
    document = _text(client, headers, "密级文档", "这份文档只有所有者可读。")
    saved = client.put(
        f"/api/knowledge/documents/{document['id']}/acl",
        headers=headers,
        json={"rules": [{"subject_type": "role", "subject": "owner", "permission": "read", "classification_min": "confidential"}]},
    )
    assert saved.status_code == 200, saved.text
    rules = client.get(f"/api/knowledge/documents/{document['id']}/acl", headers=headers).json()
    assert rules[0]["classification_min"] == "confidential"
    assert "doc.acl.update" in _audit(client, headers, "doc.acl.update")


def test_fr_doc_010_invalid(client):
    _, headers = _tenant(client, "doc010b@acme.test")
    document = _text(client, headers, "密级边界", "内容")
    bad = client.put(
        f"/api/knowledge/documents/{document['id']}/acl",
        headers=headers,
        json={"rules": [{"subject_type": "team", "subject": "x"}]},
    )
    assert bad.status_code == 422, bad.text


# ---------------------------------------------------------------- DOC-011
def test_fr_doc_011_normal(client):
    _, headers = _tenant(client, "doc011@acme.test")
    document = _text(client, headers, "重处理文档", "# 标题\n\n正文。")
    result = client.post(f"/api/knowledge/documents/{document['id']}/reprocess", headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["blocks"] >= 1
    failures = client.get("/api/knowledge/failures", headers=headers).json()
    assert isinstance(failures, list)
    assert "doc.reprocess" in _audit(client, headers, "doc.reprocess")


def test_fr_doc_011_invalid(client):
    _, headers = _tenant(client, "doc011b@acme.test")
    missing = client.post("/api/knowledge/documents/doc_missing/reprocess", headers=headers)
    assert missing.status_code == 404, missing.text
    skip_missing = client.post("/api/knowledge/failures/dfa_missing/skip", headers=headers, json={"reason": "x"})
    assert skip_missing.status_code == 404, skip_missing.text


# ---------------------------------------------------------------- DOC-012
def test_fr_doc_012_normal(client):
    _, headers = _tenant(client, "doc012@acme.test")
    document = _text(client, headers, "生命周期文档", "内容")
    state = client.get(f"/api/knowledge/documents/{document['id']}/lifecycle", headers=headers).json()
    assert state["current"] == "published"
    moved = client.post(
        f"/api/knowledge/documents/{document['id']}/lifecycle", headers=headers, json={"to_status": "offline", "reason": "过期下线"}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["to"] == "offline"
    history = client.get(f"/api/knowledge/documents/{document['id']}/lifecycle", headers=headers).json()["history"]
    assert history and history[-1]["to"] == "offline"
    assert "doc.lifecycle.transition" in _audit(client, headers, "doc.lifecycle.transition")


def test_fr_doc_012_invalid(client):
    _, headers = _tenant(client, "doc012b@acme.test")
    document = _text(client, headers, "生命周期边界", "内容")
    invalid_state = client.post(
        f"/api/knowledge/documents/{document['id']}/lifecycle", headers=headers, json={"to_status": "deleted"}
    )
    assert invalid_state.status_code == 422, invalid_state.text
    illegal = client.post(
        f"/api/knowledge/documents/{document['id']}/lifecycle", headers=headers, json={"to_status": "draft"}
    )
    assert illegal.status_code == 422, illegal.text
