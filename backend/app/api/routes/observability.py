"""可观测能力域路由（FR-OBS-001..010）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import observability

router = APIRouter()


class FeedbackIn(BaseModel):
    rating: str
    comment: str = ""


class ReviewIn(BaseModel):
    verdict: str
    note: str = ""


class AlertIn(BaseModel):
    key: str
    metric: str
    comparator: str = ">"
    threshold: float = 0
    window_minutes: int = 60
    channel: str = "inbox"
    enabled: bool = True


class LogIn(BaseModel):
    level: str = "info"
    source: str = ""
    message: str
    trace_id: str = ""
    turn_id: str = ""


class SubscriptionIn(BaseModel):
    name: str
    kind: str = "weekly"
    recipients: list[str] = Field(default_factory=list)
    enabled: bool = True


class RetentionIn(BaseModel):
    data_type: str
    days: int = 180
    action: str = "delete"
    mask_fields: list[str] = Field(default_factory=list)
    enabled: bool = True


@router.post("/chat/messages/{message_id}/feedback")
def message_feedback(
    message_id: str,
    payload: FeedbackIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.feedback(session, message_id, rating=payload.rating, comment=payload.comment)
    session.commit()
    return row


@router.get("/observability/traces")
def list_traces(
    limit: int = Query(default=50),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return observability.list_traces(session, limit=limit)


@router.get("/traces/{trace_id}")
def get_trace(
    trace_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.get_trace(session, trace_id)
    session.commit()
    return row


@router.post("/traces/{trace_id}/spans", status_code=201)
def ingest_span(
    trace_id: str,
    payload: dict,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.ingest_span(session, trace_id, payload)
    session.commit()
    return row


@router.get("/observability/retrieval")
def retrieval(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.retrieval_snapshot(session)
    session.commit()
    return row


@router.get("/observability/feedback")
def feedback_overview(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return observability.feedback_overview(session)


@router.post("/observability/feedback/{message_id}/review")
def review_feedback(
    message_id: str,
    payload: ReviewIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.review_answer(
        session, message_id, verdict=payload.verdict, note=payload.note
    )
    session.commit()
    return row


@router.get("/observability/model-usage")
def model_usage(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.model_usage(session)
    session.commit()
    return row


@router.get("/observability/workflows")
def workflow_metrics(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.workflow_metrics(session)
    session.commit()
    return row


@router.get("/observability/alerts")
def list_alerts(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return observability.list_alerts(session)


@router.post("/observability/alerts", status_code=201)
def upsert_alert(
    payload: AlertIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.upsert_alert(session, payload.model_dump())
    session.commit()
    return row


@router.post("/observability/alerts/evaluate")
def evaluate_alerts(
    window_minutes: int | None = Query(default=None),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.evaluate_alerts(session, window_minutes=window_minutes)
    session.commit()
    return row


@router.post("/observability/alerts/{event_id}/ack")
def ack_alert(
    event_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.ack_alert(session, event_id)
    session.commit()
    return row


@router.get("/observability/logs")
def query_logs(
    keyword: str = Query(default=""),
    level: str = Query(default=""),
    trace_id: str = Query(default=""),
    limit: int = Query(default=100),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    rows = observability.query_logs(
        session, keyword=keyword, level=level, trace_id=trace_id, limit=limit
    )
    session.commit()
    return rows


@router.get("/observability/logs/export")
def export_logs(
    keyword: str = Query(default=""),
    level: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> Response:
    text = observability.export_logs(session, keyword=keyword, level=level)
    session.commit()
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": 'attachment; filename="ruopu-logs.csv"'},
    )


@router.post("/observability/logs", status_code=201)
def add_log(
    payload: LogIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    observability.add_log(
        session, level=payload.level, source=payload.source, message=payload.message,
        trace_id=payload.trace_id, turn_id=payload.turn_id,
    )
    session.commit()
    return {"ok": True}


@router.get("/observability/reports")
def list_subscriptions(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return observability.list_subscriptions(session)


@router.post("/observability/reports", status_code=201)
def upsert_subscription(
    payload: SubscriptionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.upsert_subscription(session, payload.model_dump())
    session.commit()
    return row


@router.get("/admin/retention")
def list_retention(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return observability.list_retention(session)


@router.put("/admin/retention")
def upsert_retention(
    payload: RetentionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = observability.upsert_retention(session, payload.model_dump())
    session.commit()
    return row
