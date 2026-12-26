"""分块：按字符预算切分，保留页码与段落区间。"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.parsing import Segment

MAX_CHARS = 700
OVERLAP_CHARS = 120


@dataclass
class ChunkDraft:
    text: str
    page: int | None
    paragraph: int | None
    page_end: int | None
    paragraph_end: int | None
    tokens: int


def _estimate_tokens(text: str) -> int:
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return max(1, int(ascii_chars / 4) + (len(text) - ascii_chars))


def build_chunks(segments: list[Segment], *, max_chars: int = MAX_CHARS, overlap: int = OVERLAP_CHARS) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    buffer: list[Segment] = []
    size = 0

    def flush() -> None:
        nonlocal buffer, size
        if not buffer:
            return
        text = "\n\n".join(segment.text for segment in buffer).strip()
        if text:
            pages = [s.page for s in buffer if s.page is not None]
            paragraphs = [s.paragraph for s in buffer if s.paragraph is not None]
            chunks.append(
                ChunkDraft(
                    text=text,
                    page=pages[0] if pages else None,
                    paragraph=paragraphs[0] if paragraphs else None,
                    page_end=pages[-1] if pages else None,
                    paragraph_end=paragraphs[-1] if paragraphs else None,
                    tokens=_estimate_tokens(text),
                )
            )
        # 保留尾部作为下一块的开头，避免切断上下文
        tail: list[Segment] = []
        tail_size = 0
        for segment in reversed(buffer):
            if tail_size + len(segment.text) > overlap:
                break
            tail.insert(0, segment)
            tail_size += len(segment.text)
        buffer = tail
        size = tail_size

    for segment in segments:
        text = segment.text.strip()
        if not text:
            continue
        if len(text) > max_chars:
            flush()
            for start in range(0, len(text), max_chars - overlap):
                piece = text[start : start + max_chars]
                if not piece.strip():
                    continue
                chunks.append(
                    ChunkDraft(
                        text=piece.strip(),
                        page=segment.page,
                        paragraph=segment.paragraph,
                        page_end=segment.page,
                        paragraph_end=segment.paragraph,
                        tokens=_estimate_tokens(piece),
                    )
                )
            continue
        if size + len(text) > max_chars:
            flush()
        buffer.append(segment)
        size += len(text)

    flush()
    return chunks

