"""知识库路由：上传、列表、详情、删除与检索。"""

from __future__ import annotations

import functools

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import Principal, current_principal, db_session
from app.core.config import get_settings
from app.core.errors import ValidationError
from app.services import knowledge as knowledge_service
from app.services import rag as rag_service

router = APIRouter()


class TextDocumentIn(BaseModel):
    title: str = Field(default="未命名文档")
    content: str
    source_type: str = "md"
    visibility: str = "tenant"


class SearchIn(BaseModel):
    query: str
    top_k: int = 5
    strategy_id: str = ""


@router.get("/knowledge/documents")
def list_documents(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return knowledge_service.list_documents(session)


@router.post("/knowledge/documents")
async def upload_document(
    response: Response,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
    file: UploadFile | None = File(default=None),
    title: str | None = Form(default=None),
    visibility: str = Form(default="tenant"),
    ocr_fallback: bool = Form(default=False),
    payload: TextDocumentIn | None = None,
) -> dict:
    settings = get_settings()
    if file is not None:
        data = await file.read()
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise ValidationError(f"文件超过 {settings.max_upload_mb} MB 上限")
        # 解析、分块、逐块嵌入是纯同步的 CPU/IO 混合工作（8MB 文本实测 33 秒）。
        # 直接在 async 路由里调用会占住事件循环，期间健康检查、登录、对话全部停摆——
        # 普通成员上传一个正常大小文件就能让全租户 API 不可用（DEF-07）。
        # 放进线程池后请求仍然同步返回结果，但事件循环不再被阻塞。
        document = await run_in_threadpool(
            functools.partial(
                knowledge_service.ingest_file,
                session,
                filename=file.filename or "upload",
                data=data,
                title=title,
                visibility=visibility,
                ocr_fallback=ocr_fallback,
            )
        )
    else:
        raise ValidationError("请上传文件")
    session.commit()
    # 大文档走后台索引：此刻只落了结构，向量还在算。用 202 明确区分
    # 「已接受、尚未完成」，免得调用方把 indexing 当成 ready。
    if document.status == "indexing":
        response.status_code = 202
    return knowledge_service.document_row(document)


@router.post("/knowledge/text")
def add_text_document(
    payload: TextDocumentIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    document = knowledge_service.ingest_text(
        session,
        title=payload.title,
        content=payload.content,
        source_type=payload.source_type,
        visibility=payload.visibility,
    )
    session.commit()
    return knowledge_service.document_row(document)


@router.get("/knowledge/documents/{document_id}")
def get_document(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    document = knowledge_service.get_document(session, document_id)
    row = knowledge_service.document_row(document)
    if document.status == "indexing":
        # 8MB 文档要跑十几分钟，只有「正在建立索引」一个词会让人以为卡死。
        # 进度按已写向量的分块数算，读时聚合，不额外维护计数列。
        from sqlalchemy import func, select

        from app.models.knowledge import Chunk

        indexed = int(
            session.scalar(
                select(func.count())
                .select_from(Chunk)
                .where(Chunk.document_id == document.id, Chunk.embedding != "")
            )
            or 0
        )
        row["indexed_chunks"] = indexed
        row["index_progress"] = round(indexed / document.chunk_count, 4) if document.chunk_count else 0.0
    return row


@router.delete("/knowledge/documents/{document_id}")
def delete_document(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    knowledge_service.delete_document(session, document_id)
    session.commit()
    return {"deleted": True, "id": document_id}


@router.post("/knowledge/documents/{document_id}/index")
def retry_document_index(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """把没算完向量的文档重新排进后台索引（只补缺的块，不重切分块）。

    为什么需要：上游抖一下会让一篇大文档停在「部分语义」，而启动时的
    自动续跑只在进程重启时发生。没有手动入口的话，用户唯一的选择是
    删掉重传——那会把已经算好的几千块一起扔掉。
    """

    from app.services import embeddings
    from app.services import indexing

    document = knowledge_service.get_document(session, document_id)
    if not embeddings.embedding_ready():
        raise ValidationError("未配置嵌入模型（LLM_EMBEDDING_MODEL），检索只能走关键词匹配")
    if document.status == "indexing":
        return {"id": document.id, "status": "indexing", "note": "已经在索引中"}

    document.status = "indexing"
    document.error = ""
    session.flush()
    session.commit()  # 先提交，后台线程才看得到 indexing 状态
    indexing.submit(document.id, document.tenant_id, document.created_by or "")
    return {"id": document.id, "status": "indexing"}


@router.post("/knowledge/search")
def search(
    payload: SearchIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """保留既有字段语义（channel/reason/hits/top_k），并叠加混合检索、重排与拒答决策。"""

    result = rag_service.search(
        session,
        payload.query,
        top_k=payload.top_k,
        strategy_id=payload.strategy_id or None,
    )
    session.commit()
    return result
