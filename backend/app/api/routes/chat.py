"""对话链路路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.request_timing import REQUEST_STARTED_KEY
from app.services import chat as chat_service

router = APIRouter()


class SessionIn(BaseModel):
    title: str = "新对话"
    agent_key: str = "default"


class MessageIn(BaseModel):
    content: str
    use_knowledge: bool = True
    top_k: int = 3


class ToolIn(BaseModel):
    key: str
    arguments: dict = Field(default_factory=dict)


class ResumeIn(BaseModel):
    approval_id: str
    decision: str = "approved"


@router.get("/chat/sessions")
def list_sessions(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return chat_service.list_sessions(session)


@router.post("/chat/sessions")
def create_session(
    payload: SessionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = chat_service.create_session(session, title=payload.title, agent_key=payload.agent_key)
    session.commit()
    return chat_service.session_row(row)


@router.get("/chat/sessions/{chat_id}")
def get_session(
    chat_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return chat_service.session_detail(session, chat_id)


@router.post("/chat/sessions/{chat_id}/messages")
def send_message(
    chat_id: str,
    payload: MessageIn,
    request: Request,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return chat_service.send_message(
        session,
        chat_id,
        payload.content,
        use_knowledge=payload.use_knowledge,
        top_k=payload.top_k,
        # 截止时间从 HTTP 入口算起：包含鉴权、会话读取等前置查询的等待
        request_started=getattr(request.state, REQUEST_STARTED_KEY, None),
    )


@router.get("/chat/sessions/{chat_id}/events")
def get_events(
    chat_id: str,
    after_seq: int = Query(default=0),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return chat_service.events_after(session, chat_id, after_seq)


@router.post("/chat/sessions/{chat_id}/cancel")
def cancel_session(
    chat_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = chat_service.cancel(session, chat_id)
    session.commit()
    return result


@router.post("/chat/sessions/{chat_id}/tools")
def invoke_tool(
    chat_id: str,
    payload: ToolIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = chat_service.invoke_tool(session, chat_id, payload.key, payload.arguments)
    session.commit()
    return result


@router.post("/chat/sessions/{chat_id}/resume")
def resume(
    chat_id: str,
    payload: ResumeIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = chat_service.resume_after_approval(session, chat_id, payload.approval_id, payload.decision)
    session.commit()
    return result
