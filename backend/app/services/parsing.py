"""文档文本层解析：md / txt / pdf / docx / xlsx / pptx。

只处理文本层；扫描件（图片型 PDF）没有可抽取文本时明确返回不支持提示，
不假装解析成功。需要识别扫描件时由上层显式开启 OCR（见 services/ocr_tesseract.py），
本模块不隐式调用 OCR。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

from app.core.errors import ValidationError

SUPPORTED = {"md", "markdown", "txt", "html", "htm", "pdf", "docx", "xlsx", "pptx"}


class UnsupportedDocument(ValidationError):
    code = "unsupported_document"


@dataclass
class Segment:
    text: str
    page: int | None = None
    paragraph: int | None = None


def detect_kind(filename: str) -> str:
    name = (filename or "").lower()
    for ext in ("md", "markdown", "txt", "html", "htm", "pdf", "docx", "xlsx", "pptx"):
        if name.endswith("." + ext):
            return "md" if ext == "markdown" else ext
    raise UnsupportedDocument(
        "仅支持 md / txt / pdf（文本层）/ docx / xlsx / pptx；该文件类型不在支持范围"
    )


def _split_paragraphs(text: str) -> list[str]:
    blocks: list[str] = []
    buffer: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if not stripped:
            if buffer:
                blocks.append("\n".join(buffer).strip())
                buffer = []
            continue
        buffer.append(stripped)
    if buffer:
        blocks.append("\n".join(buffer).strip())
    return [block for block in blocks if block]


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _parse_plain(data: bytes) -> list[Segment]:
    text = _decode(data)
    return [Segment(text=block, paragraph=index + 1) for index, block in enumerate(_split_paragraphs(text))]


def _parse_pdf(data: bytes) -> list[Segment]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常统一转成业务错误
        raise UnsupportedDocument("PDF 无法解析，文件可能已损坏") from exc

    segments: list[Segment] = []
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001
            text = ""
        for index, block in enumerate(_split_paragraphs(text)):
            segments.append(Segment(text=block, page=page_number, paragraph=index + 1))

    if not segments:
        raise UnsupportedDocument(
        "该 PDF 没有可抽取的文本层（扫描件或纯图片）。上传时开启「扫描件走 OCR 识别」"
        "（ocr_fallback=true）可先入库再由 OCR 识别，或改用带文本层的文件"
        )
    return segments


def _parse_docx(data: bytes) -> list[Segment]:
    from docx import Document as DocxDocument

    # 扩展名只是客户端声明，内容不一定真是 OOXML。把 .docx 改成别的后缀、
    # 或者干脆传一段纯文本，python-docx 会抛 PackageNotFoundError/BadZipFile；
    # 那是「客户端的文件有问题」，不是服务端故障，必须转成 422。
    try:
        document = DocxDocument(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 第三方解析异常统一转成业务错误
        raise UnsupportedDocument("docx 无法解析，文件可能已损坏或不是 Word 文档") from exc
    segments: list[Segment] = []
    for index, paragraph in enumerate(document.paragraphs):
        text = (paragraph.text or "").strip()
        if text:
            segments.append(Segment(text=text, paragraph=index + 1))
    if not segments:
        raise UnsupportedDocument("docx 中没有可抽取的段落文本")
    return segments


def _parse_xlsx(data: bytes) -> list[Segment]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise UnsupportedDocument("xlsx 无法解析，文件可能已损坏或不是 Excel 工作簿") from exc
    segments: list[Segment] = []
    for sheet_index, sheet in enumerate(workbook.worksheets, start=1):
        for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            cells = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
            if not cells:
                continue
            segments.append(
                Segment(text=f"[{sheet.title}] " + " | ".join(cells), page=sheet_index, paragraph=row_index)
            )
    workbook.close()
    if not segments:
        raise UnsupportedDocument("xlsx 中没有可抽取的单元格文本")
    return segments


def _parse_pptx(data: bytes) -> list[Segment]:
    from pptx import Presentation

    try:
        presentation = Presentation(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise UnsupportedDocument("pptx 无法解析，文件可能已损坏或不是 PowerPoint 演示文稿") from exc
    segments: list[Segment] = []
    for slide_index, slide in enumerate(presentation.slides, start=1):
        for shape_index, shape in enumerate(slide.shapes, start=1):
            if not getattr(shape, "has_text_frame", False):
                continue
            text = (shape.text_frame.text or "").strip()
            if text:
                segments.append(Segment(text=text, page=slide_index, paragraph=shape_index))
    if not segments:
        raise UnsupportedDocument("pptx 中没有可抽取的文本")
    return segments


HTML_BLOCK_RE = re.compile(r"<\s*(p|div|h[1-6]|li|tr|br)\b[^>]*>", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_RE = re.compile(r"<\s*(script|style)\b[^>]*>.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL)


def _parse_html(data: bytes) -> list[Segment]:
    """HTML：去脚本样式、按块标签切段、反转义实体。"""

    import html as html_module

    text = _decode(data)
    text = SCRIPT_RE.sub(" ", text)
    text = HTML_BLOCK_RE.sub("\n", text)
    text = TAG_RE.sub("", text)
    text = html_module.unescape(text)
    blocks = [part.strip() for part in re.split(r"\n+", text) if part.strip()]
    if not blocks:
        raise UnsupportedDocument("html 中没有可抽取的文本")
    return [Segment(text=block, paragraph=index + 1) for index, block in enumerate(blocks)]


PARSERS = {
    "md": _parse_plain,
    "txt": _parse_plain,
    "html": _parse_html,
    "htm": _parse_html,
    "pdf": _parse_pdf,
    "docx": _parse_docx,
    "xlsx": _parse_xlsx,
    "pptx": _parse_pptx,
}


def parse_document(filename: str, data: bytes) -> tuple[str, list[Segment]]:
    kind = detect_kind(filename)
    if not data:
        raise UnsupportedDocument("文件为空")
    return kind, PARSERS[kind](data)
