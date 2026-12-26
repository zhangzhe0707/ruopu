"""文档处理能力域服务（FR-DOC-001..012）。

原文优先：所有结构化抽取都从 document_blobs 取字节现算，结果落库做缓存；
OCR 是可插拔 Provider，未安装引擎时明确 422，不伪造解析成功。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import unicodedata
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.doc import (
    DocBlock,
    DocFailure,
    DocFingerprint,
    DocLifecycleEvent,
    DocMetadata,
    DocQuality,
    DocTable,
    DocumentBlob,
    DocumentVersion,
    ImportJob,
    ImportJobItem,
    OcrPage,
    ParserRegistry,
)
from app.models.knowledge import Chunk, Document
from app.services import embeddings, knowledge, parsing, vectors as vector_store
from app.services.chunking import build_chunks

LIFECYCLE_STATES = ("draft", "pending_review", "published", "expired", "offline", "archived")
TRANSITIONS = {
    "draft": {"pending_review", "published", "archived"},
    "pending_review": {"published", "draft", "archived"},
    "published": {"expired", "offline", "archived"},
    "expired": {"published", "offline", "archived"},
    "offline": {"published", "archived"},
    "archived": set(),
}
BLOCK_KINDS = ("heading", "paragraph", "list", "table", "image")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(session: Session, action: str, target: str = "", detail=None, status: str = "ok") -> None:
    from app.services import audit as audit_service

    audit_service.log(session, action=action, target=target, detail=detail or {}, status=status)


class OcrProvider:
    """OCR 插槽：真实引擎接入前，默认实现明确报不支持。"""

    name = "null"
    available = False

    def extract(self, filename: str, data: bytes) -> list[dict]:
        raise parsing.UnsupportedDocument(
            "未安装 OCR 引擎：扫描件与图片型 PDF 无法识别。请安装 tesseract 并实现 OcrProvider，或先自行 OCR 后上传文本层文件"
        )


class NullOcr(OcrProvider):
    pass


class FakeOcr(OcrProvider):
    """测试与离线演示用：按页返回固定文本与置信度，不代表真实识别能力。"""

    name = "fake"
    available = True

    def extract(self, filename: str, data: bytes) -> list[dict]:
        return [{"page": 1, "text": f"[fake-ocr] {filename} 的识别文本", "confidence": 0.82}]


_ocr_provider: OcrProvider = NullOcr()


def set_ocr_provider(provider: OcrProvider) -> None:
    global _ocr_provider
    _ocr_provider = provider


def ocr_provider() -> OcrProvider:
    return _ocr_provider


def load_provider_from_env() -> OcrProvider:
    """按 OCR_PROVIDER 选择提供方。

    刻意不静默回落：取值写错时直接抛错，避免「配了却没生效」这种最难排查的情况。
    默认仍是 null —— 没有显式启用时，扫描件继续明确 422，不假装识别成功。
    """

    # 与其它配置一致：.env 里写也要生效，所以走 load_env_files 而不是 os.environ
    from app.core.config import load_env_files

    kind = (load_env_files().get("OCR_PROVIDER") or "null").strip().lower()
    if kind in {"", "null"}:
        provider: OcrProvider = NullOcr()
    elif kind == "fake":
        provider = FakeOcr()
    elif kind == "tesseract":
        from app.services.ocr_tesseract import TesseractOcr

        provider = TesseractOcr()
    else:
        raise ValueError(f"OCR_PROVIDER 不支持：{kind}")
    set_ocr_provider(provider)
    return provider


def _document(session: Session, document_id: str, *, role: str = "member") -> Document:
    require_role(session, role)
    ctx = require(session)
    row = session.scalars(
        select(Document).where(Document.id == str(document_id), Document.tenant_id == ctx.tenant_id)
    ).first()
    if not row:
        raise NotFound("文档不存在")
    return row


def _blob(session: Session, document: Document) -> DocumentBlob:
    row = session.get(DocumentBlob, document.id)
    if row is None:
        raise NotFound("该文档没有留存原文，无法重解析；请重新上传")
    return row


def _text_of(session: Session, document: Document) -> str:
    chunks = list(
        session.scalars(select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal))
    )
    return "\n\n".join(chunk.text for chunk in chunks).strip()


# ---------------------------------------------------------------- 解析器注册
def list_parsers(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = list(session.scalars(select(ParserRegistry).where(ParserRegistry.tenant_id == ctx.tenant_id)))
    if not rows:
        for ext in sorted(parsing.SUPPORTED):
            row = ParserRegistry(
                id=new_id("prs"),
                tenant_id=ctx.tenant_id,
                extension=ext,
                parser="builtin",
                priority=100,
                status="active",
                note="内置解析器",
            )
            session.add(row)
            rows.append(row)
        session.flush()
    return [
        {"extension": row.extension, "parser": row.parser, "priority": row.priority, "status": row.status, "note": row.note}
        for row in sorted(rows, key=lambda item: (-item.priority, item.extension))
    ]


def upsert_parser(session: Session, *, extension: str, status: str = "active", priority: int = 100, note: str = "") -> dict:
    require_role(session, "admin")
    ctx = require(session)
    ext = str(extension or "").strip().lower().lstrip(".")
    if not ext or len(ext) > 16:
        raise ValidationError("扩展名不合法")
    if ext not in parsing.SUPPORTED:
        raise ValidationError(f"没有可用的解析器处理 .{ext}；当前支持 {', '.join(sorted(parsing.SUPPORTED))}")
    if status not in {"active", "disabled"}:
        raise ValidationError("status 只能是 active/disabled")
    row = session.scalars(
        select(ParserRegistry).where(ParserRegistry.tenant_id == ctx.tenant_id, ParserRegistry.extension == ext)
    ).first()
    if row is None:
        row = ParserRegistry(id=new_id("prs"), tenant_id=ctx.tenant_id, extension=ext)
        session.add(row)
    row.parser = "builtin"
    row.priority = max(0, min(int(priority), 1000))
    row.status = status
    row.note = str(note or "")[:200]
    if status == "disabled":
        raise ValidationError("内置解析器不支持停用，否则该格式会无法入库；可改为调低优先级")
    session.flush()
    _audit(session, "doc.parser.update", f".{ext}", {"status": status, "priority": row.priority})
    return {"extension": ext, "parser": row.parser, "priority": row.priority, "status": row.status, "note": row.note}


# ---------------------------------------------------------------- 结构化抽取
def _blocks_from_text(text: str, *, page: int | None = None) -> list[dict]:
    blocks: list[dict] = []
    for index, raw in enumerate(text.splitlines()):
        line = raw.rstrip()
        if not line.strip():
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            blocks.append({"kind": "heading", "level": len(heading.group(1)), "text": heading.group(2).strip(), "paragraph": index + 1})
        elif re.match(r"^\s*([-*+]|\d+[.)])\s+", line):
            blocks.append({"kind": "list", "level": 0, "text": line.strip(), "paragraph": index + 1})
        else:
            blocks.append({"kind": "paragraph", "level": 0, "text": line.strip(), "paragraph": index + 1})
    for block in blocks:
        block["page"] = page
    return blocks


def _extract_docx(data: bytes) -> tuple[list[dict], list[dict], dict]:
    from docx import Document as DocxDocument

    try:
        document = DocxDocument(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 损坏文件是客户端问题，不是 500
        raise parsing.UnsupportedDocument("docx 无法解析，文件可能已损坏或不是 Word 文档") from exc
    blocks: list[dict] = []
    for index, paragraph in enumerate(document.paragraphs):
        text = (paragraph.text or "").strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style else ""
        level = 0
        if style.startswith("heading"):
            digits = re.findall(r"\d+", style)
            level = int(digits[0]) if digits else 1
        blocks.append(
            {"kind": "heading" if level else "paragraph", "level": level, "text": text, "paragraph": index + 1, "page": None}
        )
    tables: list[dict] = []
    for index, table in enumerate(document.tables):
        rows = [[(cell.text or "").strip() for cell in row.cells] for row in table.rows]
        tables.append({"ordinal": index, "sheet": "", "page": None, "cells": rows, "merged": []})
    props = document.core_properties
    meta = {
        "title": (props.title or "").strip(),
        "author": (props.author or "").strip(),
        "created_date": str(props.created or ""),
        "modified_date": str(props.modified or ""),
        "sections": sum(1 for block in blocks if block["kind"] == "heading"),
        "pages": 0,
    }
    return blocks, tables, meta


def _extract_xlsx(data: bytes) -> tuple[list[dict], list[dict], dict]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise parsing.UnsupportedDocument("xlsx 无法解析，文件可能已损坏或不是 Excel 工作簿") from exc
    blocks: list[dict] = []
    tables: list[dict] = []
    for sheet_index, sheet in enumerate(workbook.worksheets, start=1):
        rows = [[("" if cell is None else str(cell).strip()) for cell in row] for row in sheet.iter_rows(values_only=True)]
        rows = [row for row in rows if any(row)]
        if not rows:
            continue
        merged = [
            {"range": str(rng), "min_row": rng.min_row, "max_row": rng.max_row, "min_col": rng.min_col, "max_col": rng.max_col}
            for rng in sheet.merged_cells.ranges
        ]
        cols = max(len(row) for row in rows)
        tables.append(
            {"ordinal": len(tables), "sheet": sheet.title, "page": sheet_index, "cells": rows, "merged": merged,
             "rows": len(rows), "cols": cols}
        )
        blocks.append(
            {"kind": "table", "level": 0, "text": f"[{sheet.title}] {len(rows)} 行 × {cols} 列", "page": sheet_index, "paragraph": None}
        )
    workbook.close()
    meta = {"title": "", "author": "", "created_date": "", "modified_date": "", "sections": 0, "pages": len(workbook.sheetnames) if hasattr(workbook, "sheetnames") else len(tables)}
    return blocks, tables, meta


def _extract_pdf(data: bytes) -> tuple[list[dict], list[dict], dict]:
    kind, segments = parsing.parse_document("doc.pdf", data)
    blocks = [
        {"kind": "paragraph", "level": 0, "text": segment.text, "page": segment.page, "paragraph": segment.paragraph}
        for segment in segments
    ]
    pages = max((segment.page or 0) for segment in segments) if segments else 0
    # 版面启发式：同页出现 3 个以上「列分隔」的行按表格记录，明确标注为启发式结果
    tables: list[dict] = []
    for segment in segments:
        if segment.text.count("  ") >= 2 or segment.text.count(" | ") >= 2:
            cells = [part.strip() for part in re.split(r"\s{2,}|\s*\|\s*", segment.text) if part.strip()]
            if len(cells) >= 3:
                tables.append(
                    {"ordinal": len(tables), "sheet": "", "page": segment.page, "cells": [cells], "merged": [],
                     "rows": 1, "cols": len(cells), "heuristic": True}
                )
    return blocks, tables, {"title": "", "author": "", "created_date": "", "modified_date": "", "sections": 0, "pages": pages}


def extract_artifacts(filename: str, data: bytes) -> tuple[str, list[dict], list[dict], dict]:
    kind = parsing.detect_kind(filename)
    if kind == "docx":
        blocks, tables, meta = _extract_docx(data)
    elif kind == "xlsx":
        blocks, tables, meta = _extract_xlsx(data)
    elif kind == "pdf":
        blocks, tables, meta = _extract_pdf(data)
    else:
        _, segments = parsing.parse_document(filename, data)
        text = "\n".join(segment.text for segment in segments)
        blocks = []
        for segment in segments:
            for block in _blocks_from_text(segment.text, page=segment.page):
                blocks.append(block)
        tables = []
        meta = {"title": "", "author": "", "created_date": "", "modified_date": "",
                "sections": sum(1 for block in blocks if block["kind"] == "heading"),
                "pages": max((segment.page or 0) for segment in segments) if segments else 0}
        if not blocks and text:
            blocks = _blocks_from_text(text)
    return kind, blocks, tables, meta


def ensure_artifacts(session: Session, document: Document, *, force: bool = False) -> dict:
    """解析并缓存结构化产物；已存在且非 force 时直接复用。"""

    existing = session.scalars(
        select(DocBlock).where(DocBlock.tenant_id == document.tenant_id, DocBlock.document_id == document.id)
    ).first()
    if existing and not force:
        return {"cached": True, "blocks": _count(session, DocBlock, document.id), "tables": _count(session, DocTable, document.id)}
    blob = _blob(session, document)
    try:
        kind, blocks, tables, meta = extract_artifacts(blob.filename or document.filename, blob.data)
    except Exception as exc:  # noqa: BLE001 - 失败要进失败队列而不是静默
        record_failure(session, document, stage="parse", error=f"{exc.__class__.__name__}: {exc}")
        raise
    for model in (DocBlock, DocTable):
        for row in session.scalars(select(model).where(model.tenant_id == document.tenant_id, model.document_id == document.id)):
            session.delete(row)
    session.flush()
    for ordinal, block in enumerate(blocks):
        session.add(
            DocBlock(
                id=new_id("blk"),
                tenant_id=document.tenant_id,
                document_id=document.id,
                ordinal=ordinal,
                kind=block["kind"],
                level=block.get("level", 0),
                text=block["text"][:20000],
                page=block.get("page"),
                paragraph=block.get("paragraph"),
            )
        )
    for ordinal, table in enumerate(tables):
        session.add(
            DocTable(
                id=new_id("tbl"),
                tenant_id=document.tenant_id,
                document_id=document.id,
                ordinal=ordinal,
                sheet=table.get("sheet", "")[:120],
                page=table.get("page"),
                rows=int(table.get("rows", len(table.get("cells", [])))),
                cols=int(table.get("cols", max((len(row) for row in table.get("cells", [])), default=0))),
                cells=json.dumps(table.get("cells", []), ensure_ascii=False)[:200000],
                merged=json.dumps(table.get("merged", []), ensure_ascii=False),
            )
        )
    meta_row = session.scalars(
        select(DocMetadata).where(DocMetadata.tenant_id == document.tenant_id, DocMetadata.document_id == document.id)
    ).first()
    if meta_row is None:
        meta_row = DocMetadata(id=new_id("dmd"), tenant_id=document.tenant_id, document_id=document.id)
        session.add(meta_row)
    meta_row.title_extracted = (meta.get("title") or document.title)[:240]
    meta_row.author = str(meta.get("author") or "")[:120]
    meta_row.created_date = str(meta.get("created_date") or "")[:40]
    meta_row.modified_date = str(meta.get("modified_date") or "")[:40]
    meta_row.page_count = int(meta.get("pages") or 0)
    meta_row.section_count = int(meta.get("sections") or 0)
    meta_row.extra = json.dumps({"kind": kind, "heuristic_tables": any(t.get("heuristic") for t in tables)}, ensure_ascii=False)
    session.flush()
    ensure_fingerprint(session, document, text=_text_of(session, document))
    ensure_quality(session, document, blocks=len(blocks), tables=len(tables))
    ensure_version(session, document, text=_text_of(session, document), note="首次解析")
    _audit(session, "doc.parse", document.title, {"document_id": document.id, "kind": kind, "blocks": len(blocks), "tables": len(tables)})
    return {"cached": False, "blocks": len(blocks), "tables": len(tables), "kind": kind}


def _count(session: Session, model, document_id: str) -> int:
    return len(list(session.scalars(select(model).where(model.document_id == document_id))))


def blocks_of(session: Session, document_id: str) -> list[dict]:
    document = _document(session, document_id)
    ensure_artifacts(session, document)
    rows = session.scalars(
        select(DocBlock).where(DocBlock.document_id == document.id).order_by(DocBlock.ordinal)
    )
    return [
        {"ordinal": row.ordinal, "kind": row.kind, "level": row.level, "text": row.text, "page": row.page, "paragraph": row.paragraph}
        for row in rows
    ]


def tables_of(session: Session, document_id: str) -> list[dict]:
    document = _document(session, document_id)
    ensure_artifacts(session, document)
    rows = session.scalars(select(DocTable).where(DocTable.document_id == document.id).order_by(DocTable.ordinal))
    result = []
    for row in rows:
        cells = json.loads(row.cells or "[]")
        result.append(
            {
                "ordinal": row.ordinal,
                "sheet": row.sheet,
                "page": row.page,
                "rows": row.rows,
                "cols": row.cols,
                "cells": cells,
                "merged": json.loads(row.merged or "[]"),
                "heuristic": row.sheet == "" and row.page is not None,
            }
        )
    _audit(session, "doc.layout.extract", document.title, {"document_id": document.id, "tables": len(result)})
    return result


def metadata_of(session: Session, document_id: str) -> dict:
    document = _document(session, document_id)
    ensure_artifacts(session, document)
    row = session.scalars(
        select(DocMetadata).where(DocMetadata.document_id == document.id)
    ).first()
    if row is None:
        raise NotFound("元数据尚未生成")
    _audit(session, "doc.metadata.extract", document.title, {"document_id": document.id})
    return {
        "document_id": document.id,
        "title": row.title_extracted,
        "author": row.author,
        "created_date": row.created_date,
        "modified_date": row.modified_date,
        "page_count": row.page_count,
        "section_count": row.section_count,
        "classification": row.classification,
        "extra": json.loads(row.extra or "{}"),
    }


# ---------------------------------------------------------------- OCR
def index_ocr_text(session: Session, document: Document, pages: list[dict]) -> int:
    """把 OCR 文本变成可检索的分块。

    扫描件入库时没有分块（status=needs_ocr），识别完成后在这里补上，
    否则 OCR 只是「存了一段文字」，检索与对话仍然找不到它。
    """

    for row in session.scalars(select(Chunk).where(Chunk.document_id == document.id)):
        session.delete(row)
    session.flush()

    segments = [
        parsing.Segment(text=str(page.get("text", "")), page=int(page.get("page", 1) or 1))
        for page in pages
        if str(page.get("text", "")).strip()
    ]
    drafts = build_chunks(segments)
    if not drafts:
        raise parsing.UnsupportedDocument("OCR 未识别出可用文本，无法建立索引")

    embedded = embeddings.embed([draft.text for draft in drafts])
    for ordinal, draft in enumerate(drafts):
        vector = embedded.vectors[ordinal] if embedded.vectors else None
        session.add(
            Chunk(
                id=new_id("chk"),
                tenant_id=document.tenant_id,
                document_id=document.id,
                ordinal=ordinal,
                text=draft.text,
                page=draft.page,
                paragraph=draft.paragraph,
                page_end=draft.page_end,
                paragraph_end=draft.paragraph_end,
                tokens=draft.tokens,
                embedding=json.dumps(vector) if vector else "",
            )
        )
    document.chunk_count = len(drafts)
    document.status = "ready"
    document.embedding_channel = embedded.channel
    session.flush()
    vector_store.sync_document_vectors(session, document.id)
    return len(drafts)


def run_ocr(session: Session, document_id: str) -> dict:
    require_role(session, "member")
    document = _document(session, document_id)
    blob = _blob(session, document)
    provider = ocr_provider()
    if not provider.available:
        reason = getattr(provider, "unavailable_reason", "") or "未安装 OCR 引擎"
        record_failure(session, document, stage="ocr", error=reason)
        raise parsing.UnsupportedDocument(f"OCR 引擎不可用：{reason}")
    try:
        pages = provider.extract(blob.filename, blob.data)
    except parsing.UnsupportedDocument as exc:
        # 渲染器缺失、引擎报错、识别为空都落在失败队列里，便于重试与排查
        record_failure(session, document, stage="ocr", error=str(exc))
        raise

    for row in session.scalars(select(OcrPage).where(OcrPage.document_id == document.id)):
        session.delete(row)
    session.flush()
    for page in pages:
        session.add(
            OcrPage(
                id=new_id("ocr"),
                tenant_id=document.tenant_id,
                document_id=document.id,
                page=int(page.get("page", 1)),
                status="succeeded",
                provider=provider.name,
                confidence=float(page.get("confidence", 0.0)),
                text=str(page.get("text", ""))[:20000],
            )
        )
    session.flush()

    indexed = 0
    if document.status == "needs_ocr":
        indexed = index_ocr_text(session, document, pages)

    _audit(session, "doc.ocr.run", document.title, {"document_id": document.id, "pages": len(pages), "provider": provider.name})
    return {
        "document_id": document.id,
        "provider": provider.name,
        "pages": [{"page": page.get("page", 1), "confidence": page.get("confidence", 0), "text": page.get("text", "")} for page in pages],
        "indexed_chunks": indexed,
        "note": "tesseract 识别结果写入 ocr_pages；扫描件（status=needs_ocr）识别成功后重建分块与向量并转为 ready",
    }


def ocr_pages(session: Session, document_id: str) -> list[dict]:
    _document(session, document_id)
    rows = session.scalars(select(OcrPage).where(OcrPage.document_id == str(document_id)).order_by(OcrPage.page))
    return [
        {"page": row.page, "status": row.status, "provider": row.provider, "confidence": row.confidence, "text": row.text, "error": row.error}
        for row in rows
    ]


# ---------------------------------------------------------------- 指纹 / 去重
def _shingles(text: str, size: int = 8, cap: int = 600) -> list[str]:
    value = re.sub(r"\s+", "", text.lower())
    if len(value) <= size:
        return [value] if value else []
    return sorted({value[index : index + size] for index in range(len(value) - size + 1)})[:cap]


def ensure_fingerprint(session: Session, document: Document, *, text: str = "") -> DocFingerprint:
    row = session.scalars(
        select(DocFingerprint).where(DocFingerprint.tenant_id == document.tenant_id, DocFingerprint.document_id == document.id)
    ).first()
    if row is None:
        row = DocFingerprint(id=new_id("fpt"), tenant_id=document.tenant_id, document_id=document.id)
        session.add(row)
    row.sha256 = document.sha256 or hashlib.sha256(text.encode("utf-8")).hexdigest()
    row.shingles = json.dumps(_shingles(text))
    session.flush()
    return row


def duplicates(session: Session, *, threshold: float = 0.8) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    documents = list(session.scalars(select(Document).where(Document.tenant_id == ctx.tenant_id)))
    for document in documents:
        if session.scalars(
            select(DocFingerprint).where(DocFingerprint.tenant_id == ctx.tenant_id, DocFingerprint.document_id == document.id)
        ).first() is None:
            ensure_fingerprint(session, document, text=_text_of(session, document))
    rows = list(session.scalars(select(DocFingerprint).where(DocFingerprint.tenant_id == ctx.tenant_id)))
    titles = {document.id: document.title for document in documents}
    groups: list[dict] = []
    seen: set[str] = set()
    for index, left in enumerate(rows):
        if left.document_id in seen:
            continue
        members = [left.document_id]
        for right in rows[index + 1 :]:
            if right.document_id in seen:
                continue
            if left.sha256 and left.sha256 == right.sha256:
                members.append(right.document_id)
            else:
                a = set(json.loads(left.shingles or "[]"))
                b = set(json.loads(right.shingles or "[]"))
                if a and b and len(a & b) / len(a | b) >= threshold:
                    members.append(right.document_id)
        if len(members) > 1:
            seen.update(members)
            groups.append(
                {
                    "kind": "exact" if len({next(r.sha256 for r in rows if r.document_id == m) for m in members}) == 1 else "similar",
                    "documents": [{"id": m, "title": titles.get(m, ""), "dup_status": next(r.dup_status for r in rows if r.document_id == m)} for m in members],
                    "suggestion": "保留最早入库的一份，其余标记为忽略或合并",
                }
            )
    return groups


def resolve_duplicate(session: Session, document_id: str, *, action: str, keep_id: str = "") -> dict:
    require_role(session, "admin")
    ctx = require(session)
    if action not in {"merge", "keep", "ignore"}:
        raise ValidationError("action 只能是 merge/keep/ignore")
    document = _document(session, document_id)
    row = session.scalars(
        select(DocFingerprint).where(DocFingerprint.tenant_id == ctx.tenant_id, DocFingerprint.document_id == document.id)
    ).first()
    if row is None:
        raise NotFound("该文档没有指纹，请先解析")
    row.dup_status = {"merge": "merged", "keep": "kept", "ignore": "ignored"}[action]
    row.dup_of = str(keep_id or "")[:64]
    session.flush()
    _audit(session, "doc.dedupe.resolve", document.title, {"document_id": document.id, "action": action, "keep_id": row.dup_of})
    return {"document_id": document.id, "dup_status": row.dup_status, "dup_of": row.dup_of}


# ---------------------------------------------------------------- 版本
def ensure_version(session: Session, document: Document, *, text: str, note: str = "") -> DocumentVersion:
    rows = list(session.scalars(select(DocumentVersion).where(DocumentVersion.document_id == document.id)))
    if rows:
        return next((row for row in rows if row.is_active), rows[0])
    row = DocumentVersion(
        id=new_id("dvr"),
        tenant_id=document.tenant_id,
        document_id=document.id,
        version=1,
        title=document.title,
        sha256=document.sha256,
        chunk_count=document.chunk_count,
        text_snapshot=text[:200000],
        note=note,
        is_active=True,
        created_by=require(session).user_id or "",
    )
    session.add(row)
    session.flush()
    return row


def version_row(row: DocumentVersion) -> dict:
    return {
        "version": row.version,
        "title": row.title,
        "sha256": row.sha256,
        "chunk_count": row.chunk_count,
        "note": row.note,
        "is_active": row.is_active,
        "created_at": row.created_at.isoformat(),
    }


def list_versions(session: Session, document_id: str) -> list[dict]:
    document = _document(session, document_id)
    ensure_artifacts(session, document)
    rows = session.scalars(
        select(DocumentVersion).where(DocumentVersion.document_id == document.id).order_by(DocumentVersion.version.desc())
    )
    return [version_row(row) for row in rows]


def create_version(session: Session, document_id: str, *, note: str = "") -> dict:
    require_role(session, "admin")
    document = _document(session, document_id)
    ensure_artifacts(session, document)
    rows = list(session.scalars(select(DocumentVersion).where(DocumentVersion.document_id == document.id)))
    next_version = max((row.version for row in rows), default=0) + 1
    text = _text_of(session, document)
    for row in rows:
        row.is_active = False
    row = DocumentVersion(
        id=new_id("dvr"),
        tenant_id=document.tenant_id,
        document_id=document.id,
        version=next_version,
        title=document.title,
        sha256=document.sha256,
        chunk_count=document.chunk_count,
        text_snapshot=text[:200000],
        note=str(note or "手动创建版本")[:300],
        is_active=True,
        created_by=require(session).user_id or "",
    )
    session.add(row)
    session.flush()
    _audit(session, "doc.version.create", document.title, {"document_id": document.id, "version": next_version, "chunks": document.chunk_count})
    return version_row(row)


def activate_version(session: Session, document_id: str, version: int) -> dict:
    require_role(session, "admin")
    document = _document(session, document_id)
    rows = list(session.scalars(select(DocumentVersion).where(DocumentVersion.document_id == document.id)))
    target = next((row for row in rows if row.version == int(version)), None)
    if target is None:
        raise NotFound("版本不存在")
    for row in rows:
        row.is_active = row.id == target.id
    # 只重建这一份文档的切片，不影响其他文档
    for chunk in session.scalars(select(Chunk).where(Chunk.document_id == document.id)):
        session.delete(chunk)
    session.flush()
    segments = [
        parsing.Segment(text=part.strip(), page=None, paragraph=index + 1)
        for index, part in enumerate(part for part in target.text_snapshot.split("\n\n") if part.strip())
    ]
    drafts = build_chunks(segments)
    embedded = embeddings.embed([draft.text for draft in drafts])
    for ordinal, draft in enumerate(drafts):
        vector = embedded.vectors[ordinal] if embedded.vectors else None
        session.add(
            Chunk(
                id=new_id("chk"),
                tenant_id=document.tenant_id,
                document_id=document.id,
                ordinal=ordinal,
                text=draft.text,
                page=draft.page,
                paragraph=draft.paragraph,
                page_end=draft.page_end,
                paragraph_end=draft.paragraph_end,
                tokens=draft.tokens,
                embedding=json.dumps(vector) if vector else "",
            )
        )
    document.chunk_count = len(drafts)
    document.embedding_channel = embedded.channel
    target.chunk_count = len(drafts)
    session.flush()
    vector_store.sync_document_vectors(session, document.id)
    return {"document_id": document.id, "active_version": target.version, "chunks": len(drafts), "text_chars": len(target.text_snapshot)}


# ---------------------------------------------------------------- 质量
def ensure_quality(session: Session, document: Document, *, blocks: int = 0, tables: int = 0) -> DocQuality:
    row = session.scalars(
        select(DocQuality).where(DocQuality.tenant_id == document.tenant_id, DocQuality.document_id == document.id)
    ).first()
    if row is None:
        row = DocQuality(id=new_id("dql"), tenant_id=document.tenant_id, document_id=document.id)
        session.add(row)
    elif row.corrected_by:
        # 人工校正后不再用自动算法覆盖，避免「改完又被算回去」
        return row
    text = _text_of(session, document)
    page_count = max(1, session.scalars(select(DocMetadata).where(DocMetadata.document_id == document.id)).first().page_count if session.scalars(select(DocMetadata).where(DocMetadata.document_id == document.id)).first() else 1)
    row.completeness = round(min(1.0, len(text) / max(400, page_count * 600)), 4)
    row.garbled_ratio = round(text.count("\ufffd") / max(1, len(text)), 4)
    row.table_fidelity = 1.0 if tables and blocks else (0.5 if tables or blocks else 0.0)
    ocr = list(session.scalars(select(OcrPage).where(OcrPage.document_id == document.id)))
    row.ocr_confidence = round(sum(page.confidence for page in ocr) / len(ocr), 4) if ocr else 0.0
    row.score = round(
        0.4 * row.completeness + 0.2 * (1 - row.garbled_ratio) + 0.2 * row.table_fidelity + 0.2 * row.ocr_confidence, 4
    )
    session.flush()
    return row


def quality_of(session: Session, document_id: str) -> dict:
    document = _document(session, document_id)
    ensure_artifacts(session, document)
    row = ensure_quality(session, document, blocks=_count(session, DocBlock, document.id), tables=_count(session, DocTable, document.id))
    return {
        "document_id": document.id,
        "completeness": row.completeness,
        "garbled_ratio": row.garbled_ratio,
        "table_fidelity": row.table_fidelity,
        "ocr_confidence": row.ocr_confidence,
        "score": row.score,
        "corrected_by": row.corrected_by,
        "note": row.note,
        "weights": "完整度 0.4 / 无乱码 0.2 / 表格还原 0.2 / OCR 置信度 0.2",
    }


def correct_quality(session: Session, document_id: str, *, score: float | None = None, note: str = "") -> dict:
    require_role(session, "admin")
    document = _document(session, document_id)
    row = ensure_quality(session, document)
    if score is not None:
        value = float(score)
        if not 0 <= value <= 1:
            raise ValidationError("score 必须在 0–1 之间")
        row.score = round(value, 4)
    row.corrected_by = require(session).user_id or ""
    row.note = str(note or "人工校正")[:300]
    session.flush()
    _audit(session, "doc.quality.correct", document.title, {"document_id": document.id, "score": row.score, "note": row.note})
    return quality_of(session, document.id)


# ---------------------------------------------------------------- 失败与重处理
def record_failure(session: Session, document: Document | None, *, stage: str, error: str, filename: str = "") -> DocFailure:
    ctx = require(session)
    row = DocFailure(
        id=new_id("dfa"),
        tenant_id=ctx.tenant_id,
        document_id=document.id if document else "",
        filename=(filename or (document.title if document else ""))[:240],
        stage=stage[:24],
        error=str(error)[:400],
        attempts=1,
        status="open",
        last_at=_now(),
    )
    session.add(row)
    session.flush()
    return row


def list_failures(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(DocFailure).where(DocFailure.tenant_id == ctx.tenant_id).order_by(DocFailure.created_at.desc()).limit(100)
    )
    return [
        {"id": row.id, "document_id": row.document_id, "filename": row.filename, "stage": row.stage,
         "error": row.error, "attempts": row.attempts, "status": row.status}
        for row in rows
    ]


def reprocess(session: Session, document_id: str) -> dict:
    require_role(session, "admin")
    document = _document(session, document_id)
    result = ensure_artifacts(session, document, force=True)
    for row in session.scalars(
        select(DocFailure).where(DocFailure.tenant_id == document.tenant_id, DocFailure.document_id == document.id)
    ):
        row.status = "resolved"
        row.attempts += 1
        row.last_at = _now()
    session.flush()
    _audit(session, "doc.reprocess", document.title, {"document_id": document.id, "blocks": result.get("blocks")})
    return {"document_id": document.id, **result}


def skip_failure(session: Session, failure_id: str, *, reason: str = "") -> dict:
    require_role(session, "admin")
    ctx = require(session)
    row = session.scalars(
        select(DocFailure).where(DocFailure.id == str(failure_id), DocFailure.tenant_id == ctx.tenant_id)
    ).first()
    if row is None:
        raise NotFound("失败记录不存在")
    row.status = "skipped"
    row.error = (row.error + f"；人工跳过：{reason}")[:400]
    session.flush()
    _audit(session, "doc.reprocess", row.filename, {"failure_id": row.id, "action": "skip", "reason": reason})
    return {"id": row.id, "status": row.status}


# ---------------------------------------------------------------- 批量导入
def job_row(session: Session, row: ImportJob) -> dict:
    items = list(session.scalars(select(ImportJobItem).where(ImportJobItem.job_id == row.id)))
    return {
        "id": row.id,
        "status": row.status,
        "total": row.total,
        "processed": row.processed,
        "succeeded": row.succeeded,
        "failed": row.failed,
        "cancelled": row.cancelled,
        "progress": int(row.processed * 100 / max(1, row.total)),
        "items": [
            {"filename": item.filename, "status": item.status, "error": item.error, "attempts": item.attempts, "document_id": item.document_id}
            for item in items
        ],
    }


def start_import(session: Session, files: list[tuple[str, bytes]], *, visibility: str = "tenant") -> ImportJob:
    require_role(session, "member")
    ctx = require(session)
    if not files:
        raise ValidationError("没有待导入的文件")
    job = ImportJob(
        id=new_id("imp"),
        tenant_id=ctx.tenant_id,
        status="running",
        total=len(files),
        processed=0,
        succeeded=0,
        failed=0,
        cancelled=False,
        created_by=ctx.user_id or "",
        started_at=_now(),
    )
    session.add(job)
    session.flush()
    items = []
    for filename, _ in files:
        item = ImportJobItem(id=new_id("ipi"), tenant_id=ctx.tenant_id, job_id=job.id, filename=filename[:240])
        session.add(item)
        items.append(item)
    session.flush()
    for (filename, data), item in zip(files, items):
        if job.cancelled:
            item.status = "skipped"
            continue
        item.attempts += 1
        try:
            document = knowledge.ingest_file(session, filename=filename, data=data, visibility=visibility)
            item.status = "succeeded"
            item.document_id = document.id
            job.succeeded += 1
        except Exception as exc:  # noqa: BLE001 - 单文件失败不影响其他文件
            item.status = "failed"
            item.error = f"{exc.__class__.__name__}: {exc}"[:400]
            job.failed += 1
            record_failure(session, None, stage="import", error=item.error, filename=filename)
        job.processed += 1
        session.flush()
    job.status = "cancelled" if job.cancelled else "completed"
    job.finished_at = _now()
    session.flush()
    _audit(session, "doc.import.start", job.id, {"total": job.total, "succeeded": job.succeeded, "failed": job.failed})
    return job


def cancel_import(session: Session, job_id: str) -> dict:
    require_role(session, "member")
    ctx = require(session)
    row = session.scalars(
        select(ImportJob).where(ImportJob.id == str(job_id), ImportJob.tenant_id == ctx.tenant_id)
    ).first()
    if row is None:
        raise NotFound("导入任务不存在")
    row.cancelled = True
    if row.status == "running":
        row.status = "cancelled"
        row.finished_at = _now()
    session.flush()
    return job_row(session, row)


def get_import_job(session: Session, job_id: str) -> dict:
    require_role(session, "member")
    ctx = require(session)
    row = session.scalars(
        select(ImportJob).where(ImportJob.id == str(job_id), ImportJob.tenant_id == ctx.tenant_id)
    ).first()
    if row is None:
        raise NotFound("导入任务不存在")
    return job_row(session, row)


def list_import_jobs(session: Session) -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    rows = session.scalars(
        select(ImportJob).where(ImportJob.tenant_id == ctx.tenant_id).order_by(ImportJob.created_at.desc()).limit(20)
    )
    return [job_row(session, row) for row in rows]


def retry_import_item(session: Session, job_id: str, filename: str) -> dict:
    """重试单个失败项：需要调用方重新提供字节，这里只重置状态并说明原因。"""

    require_role(session, "admin")
    job = get_import_job(session, job_id)
    item = next((row for row in job["items"] if row["filename"] == filename), None)
    if item is None:
        raise NotFound("导入项不存在")
    if item["status"] != "failed":
        raise Conflict("只有失败项可以重试")
    return {"job_id": job_id, "filename": filename, "status": "ready_for_retry", "note": "原文未留存，请重新提交该文件以重试"}


# ---------------------------------------------------------------- 生命周期
def current_lifecycle(session: Session, document: Document) -> str:
    row = session.scalars(
        select(DocLifecycleEvent)
        .where(DocLifecycleEvent.tenant_id == document.tenant_id, DocLifecycleEvent.document_id == document.id)
        .order_by(DocLifecycleEvent.created_at.desc())
    ).first()
    if row is not None:
        return row.to_status
    return "published" if document.status == "ready" else "draft"


def transition(session: Session, document_id: str, *, to_status: str, reason: str = "") -> dict:
    require_role(session, "admin")
    document = _document(session, document_id)
    target = str(to_status or "").strip()
    if target not in LIFECYCLE_STATES:
        raise ValidationError(f"状态只能是 {'/'.join(LIFECYCLE_STATES)}")
    current = current_lifecycle(session, document)
    if target == current:
        raise ValidationError(f"文档已经是「{target}」状态")
    if target not in TRANSITIONS[current]:
        raise ValidationError(f"不允许从「{current}」流转到「{target}」")
    row = DocLifecycleEvent(
        id=new_id("dlc"),
        tenant_id=document.tenant_id,
        document_id=document.id,
        from_status=current,
        to_status=target,
        reason=str(reason or "")[:300],
        actor=require(session).user_id or "",
    )
    session.add(row)
    session.flush()
    _audit(session, "doc.lifecycle.transition", document.title, {"document_id": document.id, "from": current, "to": target, "reason": reason})
    return {"document_id": document.id, "from": current, "to": target, "allowed": sorted(TRANSITIONS[target])}


def lifecycle(session: Session, document_id: str) -> dict:
    document = _document(session, document_id)
    rows = session.scalars(
        select(DocLifecycleEvent).where(DocLifecycleEvent.document_id == document.id).order_by(DocLifecycleEvent.created_at)
    )
    current = current_lifecycle(session, document)
    return {
        "document_id": document.id,
        "current": current,
        "allowed": sorted(TRANSITIONS[current]),
        "history": [
            {"from": row.from_status, "to": row.to_status, "reason": row.reason, "at": row.created_at.isoformat()}
            for row in rows
        ],
    }
