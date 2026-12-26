"""文档处理能力域模型（FR-DOC-001..012）。

原文留存（document_blobs）是这一层的关键：没有原文就无法重解析、无法做版本、
无法在换切分策略后真正重建，所以入库时同时落一份字节与一份抽取文本。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class ParserRegistry(Base, IdMixin, TimestampMixin):
    """解析路由表：扩展名 → 解析器，可启停与调优先级；内置解析器由代码提供。"""

    __tablename__ = "parser_registry"
    __table_args__ = (UniqueConstraint("tenant_id", "extension", name="uq_parser_ext"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    extension: Mapped[str] = mapped_column(String(24), nullable=False)
    parser: Mapped[str] = mapped_column(String(40), default="builtin", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    note: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class DocumentBlob(Base, TimestampMixin):
    """原文留存：重解析、版本、换策略重建都从这里取字节。"""

    __tablename__ = "document_blobs"

    document_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    filename: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class DocBlock(Base, IdMixin, TimestampMixin):
    """结构化文本块：标题层级、段落、列表、表格说明与图片说明。"""

    __tablename__ = "doc_blocks"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="paragraph", nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paragraph: Mapped[int | None] = mapped_column(Integer, nullable=True)


class OcrPage(Base, IdMixin, TimestampMixin):
    """OCR 结果：按页记录 provider、置信度与失败原因。"""

    __tablename__ = "ocr_pages"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    page: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    provider: Mapped[str] = mapped_column(String(40), default="null", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class DocTable(Base, IdMixin, TimestampMixin):
    """表格与版面：工作表、行列数、单元格与合并区域。"""

    __tablename__ = "doc_tables"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sheet: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cols: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cells: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    merged: Mapped[str] = mapped_column(Text, default="[]", nullable=False)


class DocMetadata(Base, IdMixin, TimestampMixin):
    """结构与元数据：标题、作者、日期、页码数、章节数与密级。"""

    __tablename__ = "doc_metadata"
    __table_args__ = (UniqueConstraint("tenant_id", "document_id", name="uq_doc_metadata"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    title_extracted: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    author: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_date: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    modified_date: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    section_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    classification: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)
    extra: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class ImportJob(Base, IdMixin, TimestampMixin):
    """批量导入任务：总数、进度、成功失败、可取消。"""

    __tablename__ = "import_jobs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ImportJobItem(Base, IdMixin, TimestampMixin):
    """单文件导入项：状态、错误、尝试次数与产出的文档 id。"""

    __tablename__ = "import_job_items"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    job_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    filename: Mapped[str] = mapped_column(String(240), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    error: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DocFingerprint(Base, IdMixin, TimestampMixin):
    """去重指纹：精确哈希 + 词片集合，支持精确与非精确重复判定。"""

    __tablename__ = "doc_fingerprints"
    __table_args__ = (UniqueConstraint("tenant_id", "document_id", name="uq_fingerprint_doc"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    shingles: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    dup_status: Mapped[str] = mapped_column(String(16), default="unique", nullable=False)
    dup_of: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DocumentVersion(Base, IdMixin, TimestampMixin):
    """文档版本：版本号、文本快照、切片数与激活标记。"""

    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version", name="uq_doc_version"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    text_snapshot: Mapped[str] = mapped_column(Text, default="", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DocQuality(Base, IdMixin, TimestampMixin):
    """解析质量：完整度、乱码率、表格还原度、OCR 置信度与人工校正。"""

    __tablename__ = "doc_quality"
    __table_args__ = (UniqueConstraint("tenant_id", "document_id", name="uq_doc_quality"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    completeness: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    garbled_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    table_fidelity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ocr_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    corrected_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class DocFailure(Base, IdMixin, TimestampMixin):
    """失败任务队列：阶段、原因、尝试次数与处理状态。"""

    __tablename__ = "doc_failures"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    stage: Mapped[str] = mapped_column(String(24), default="parse", nullable=False)
    error: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DocLifecycleEvent(Base, IdMixin, TimestampMixin):
    """生命周期流转：草稿/待审核/已发布/已过期/已下线/已归档。"""

    __tablename__ = "doc_lifecycle_events"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    from_status: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    to_status: Mapped[str] = mapped_column(String(24), default="published", nullable=False)
    reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="", nullable=False)
