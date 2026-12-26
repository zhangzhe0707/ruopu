"""知识库验收：多格式解析、检索命中与引用、跨租户隔离、关键词回退。"""

from __future__ import annotations

import io

from tests.conftest import auth_headers, register_tenant


def _pdf_bytes(text: str | None) -> bytes:
    """构造最小合法 PDF（含或不含文本层），用于验证文本层解析与扫描件判定。"""

    content = b""
    if text:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", "replace")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode()
    )
    return bytes(out)


def _docx_bytes(text: str) -> bytes:
    from docx import Document as DocxDocument

    document = DocxDocument()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes(rows: list[list[str]]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "报销制度"
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pptx_bytes(text: str) -> bytes:
    from pptx import Presentation

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = text
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def _upload(client, headers, filename: str, data: bytes, title: str | None = None):
    return client.post(
        "/api/knowledge/documents",
        headers=headers,
        files={"file": (filename, data, "application/octet-stream")},
        data={"title": title or filename, "visibility": "tenant"},
    )


def test_multiformat_ingest_and_retrieval(client):
    owner = register_tenant(client, email="kb@acme.test", tenant_name="KB 租户")
    headers = auth_headers(owner)

    samples = [
        ("policy.md", "# 差旅政策\n\n出差结束后 15 个工作日内提交报销单。".encode("utf-8"), "差旅政策"),
        ("notes.txt", "年假每年 10 天，需提前 3 个工作日在系统申请。".encode("utf-8"), "年假说明"),
        ("manual.pdf", _pdf_bytes("Password reset requires an email verification code."), "PDF 手册"),
        ("guide.docx", _docx_bytes("新员工入职需完成信息安全培训。"), "入职指引"),
        ("budget.xlsx", _xlsx_bytes([["部门", "预算"], ["研发", "一百二十万元"]]), "预算表"),
        ("deck.pptx", _pptx_bytes("季度目标：客户续约率达到 90%"), "季度目标"),
    ]
    for filename, data, title in samples:
        response = _upload(client, headers, filename, data, title)
        assert response.status_code == 200, f"{filename}: {response.text}"
        body = response.json()
        assert body["status"] == "ready"
        assert body["chunk_count"] >= 1
        assert body["embedding_channel"] in {"keyword", "semantic"}

    documents = client.get("/api/knowledge/documents", headers=headers).json()
    assert len(documents) == len(samples)
    kinds = {doc["source_type"] for doc in documents}
    assert {"md", "txt", "pdf", "docx", "xlsx", "pptx"} <= kinds

    cases = [
        ("报销多久内提交", "差旅政策"),
        ("年假几天", "年假说明"),
        ("password reset", "PDF 手册"),
        ("信息安全培训", "入职指引"),
        ("研发预算", "预算表"),
        ("客户续约率", "季度目标"),
    ]
    for query, expected_title in cases:
        result = client.post("/api/knowledge/search", headers=headers, json={"query": query, "top_k": 5})
        assert result.status_code == 200, result.text
        payload = result.json()
        assert payload["hits"], f"查询「{query}」没有命中"
        titles = [hit["title"] for hit in payload["hits"]]
        assert expected_title in titles, f"查询「{query}」命中 {titles}"
        top = payload["hits"][0]
        assert top["citation"]
        assert top["snippet"]


def test_retrieval_reports_keyword_fallback(client):
    owner = register_tenant(client, email="kb2@acme.test", tenant_name="KB2")
    headers = auth_headers(owner)
    client.post(
        "/api/knowledge/text",
        headers=headers,
        json={"title": "权限说明", "content": "管理员可以重置成员密码，普通成员不可以。"},
    )
    result = client.post("/api/knowledge/search", headers=headers, json={"query": "谁能重置密码"})
    payload = result.json()
    assert payload["channel"] == "keyword", payload
    assert "未配置" in payload["reason"] or "关键词" in payload["reason"]
    assert payload["hits"]


def test_cross_tenant_retrieval_is_empty(client):
    acme = register_tenant(client, email="kb3@acme.test", tenant_name="Acme")
    globex = register_tenant(client, email="kb3@globex.test", tenant_name="Globex")

    client.post(
        "/api/knowledge/text",
        headers=auth_headers(acme),
        json={"title": "机密制度", "content": "Acme 的独家报价是每席位 999 元。"},
    )

    own = client.post(
        "/api/knowledge/search", headers=auth_headers(acme), json={"query": "独家报价"}
    ).json()
    assert own["hits"], own

    other = client.post(
        "/api/knowledge/search", headers=auth_headers(globex), json={"query": "独家报价"}
    ).json()
    assert other["hits"] == [], other
    assert other["channel"] == "empty"

    # 直接按 id 读取他租户文档也必须 404
    document_id = own["hits"][0]["document_id"]
    assert client.get(f"/api/knowledge/documents/{document_id}", headers=auth_headers(globex)).status_code == 404


def test_scanned_pdf_rejected(client):
    owner = register_tenant(client, email="kb4@acme.test", tenant_name="KB4")
    response = _upload(client, auth_headers(owner), "scan.pdf", _pdf_bytes(None), "扫描件")
    assert response.status_code == 422, response.text
    assert "OCR" in response.text or "文本层" in response.text

