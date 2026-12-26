"""文档处理能力域路由（FR-DOC-001..012）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import doc as doc_service

router = APIRouter()


class ParserIn(BaseModel):
    extension: str
    status: str = "active"
    priority: int = 100
    note: str = ""


class VersionIn(BaseModel):
    note: str = ""


class QualityIn(BaseModel):
    score: float | None = None
    note: str = ""


class DuplicateIn(BaseModel):
    action: str
    keep_id: str = ""


class SkipIn(BaseModel):
    reason: str = ""


class LifecycleIn(BaseModel):
    to_status: str
    reason: str = ""


@router.get("/knowledge/parsers")
def list_parsers(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return doc_service.list_parsers(session)


@router.post("/knowledge/parsers")
def upsert_parser(
    payload: ParserIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.upsert_parser(
        session, extension=payload.extension, status=payload.status, priority=payload.priority, note=payload.note
    )
    session.commit()
    return result


@router.get("/knowledge/documents/duplicates")
def duplicates(
    threshold: float = Query(default=0.8),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    result = doc_service.duplicates(session, threshold=max(0.0, min(float(threshold), 1.0)))
    session.commit()
    return result


@router.post("/knowledge/documents/{document_id}/duplicates")
def resolve_duplicate(
    document_id: str,
    payload: DuplicateIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.resolve_duplicate(session, document_id, action=payload.action, keep_id=payload.keep_id)
    session.commit()
    return result


@router.get("/knowledge/documents/{document_id}/blocks")
def blocks(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    result = doc_service.blocks_of(session, document_id)
    session.commit()
    return result


@router.get("/knowledge/documents/{document_id}/tables")
def tables(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    result = doc_service.tables_of(session, document_id)
    session.commit()
    return result


@router.get("/knowledge/documents/{document_id}/metadata")
def metadata(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.metadata_of(session, document_id)
    session.commit()
    return result


@router.post("/knowledge/documents/{document_id}/ocr")
def run_ocr(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    try:
        result = doc_service.run_ocr(session, document_id)
    except Exception:
        # 失败也要把失败队列落库：异常路径默认会回滚，这里先提交再抛
        session.commit()
        raise
    session.commit()
    return result


@router.get("/knowledge/documents/{document_id}/ocr")
def get_ocr(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return doc_service.ocr_pages(session, document_id)


@router.get("/knowledge/documents/{document_id}/versions")
def list_versions(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    result = doc_service.list_versions(session, document_id)
    session.commit()
    return result


@router.post("/knowledge/documents/{document_id}/versions")
def create_version(
    document_id: str,
    payload: VersionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.create_version(session, document_id, note=payload.note)
    session.commit()
    return result


@router.post("/knowledge/documents/{document_id}/versions/{version}/activate")
def activate_version(
    document_id: str,
    version: int,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.activate_version(session, document_id, version)
    session.commit()
    return result


@router.get("/knowledge/documents/{document_id}/quality")
def quality(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.quality_of(session, document_id)
    session.commit()
    return result


@router.patch("/knowledge/documents/{document_id}/quality")
def correct_quality(
    document_id: str,
    payload: QualityIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.correct_quality(session, document_id, score=payload.score, note=payload.note)
    session.commit()
    return result


@router.get("/knowledge/failures")
def list_failures(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return doc_service.list_failures(session)


@router.post("/knowledge/documents/{document_id}/reprocess")
def reprocess(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.reprocess(session, document_id)
    session.commit()
    return result


@router.post("/knowledge/failures/{failure_id}/skip")
def skip_failure(
    failure_id: str,
    payload: SkipIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.skip_failure(session, failure_id, reason=payload.reason)
    session.commit()
    return result


@router.get("/knowledge/import-jobs")
def list_import_jobs(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return doc_service.list_import_jobs(session)


@router.post("/knowledge/import-jobs")
async def create_import_job(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
    files: list[UploadFile] = File(default_factory=list),
    visibility: str = Form(default="tenant"),
) -> dict:
    payload: list[tuple[str, bytes]] = []
    for upload in files or []:
        payload.append((upload.filename or "upload", await upload.read()))
    job = doc_service.start_import(session, payload, visibility=visibility)
    session.commit()
    return doc_service.job_row(session, job)


@router.get("/knowledge/import-jobs/{job_id}")
def get_import_job(
    job_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return doc_service.get_import_job(session, job_id)


@router.post("/knowledge/import-jobs/{job_id}/cancel")
def cancel_import_job(
    job_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.cancel_import(session, job_id)
    session.commit()
    return result


@router.post("/knowledge/import-jobs/{job_id}/items/{filename}/retry")
def retry_import_item(
    job_id: str,
    filename: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return doc_service.retry_import_item(session, job_id, filename)


@router.get("/knowledge/documents/{document_id}/lifecycle")
def lifecycle(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return doc_service.lifecycle(session, document_id)


@router.post("/knowledge/documents/{document_id}/lifecycle")
def transition(
    document_id: str,
    payload: LifecycleIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = doc_service.transition(session, document_id, to_status=payload.to_status, reason=payload.reason)
    session.commit()
    return result
