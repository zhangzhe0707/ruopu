"""可观测服务（FR-OBS-001..010）。"""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.conversation import ChatMessage
from app.models.observability import (
    AlertEvent,
    AlertRule,
    AnswerFeedback,
    LogEntry,
    MessageFeedback,
    ReportSubscription,
    RetentionPolicy,
    RetrievalMetric,
    TraceSpan,
    UsageBreakdown,
    WorkflowRunMetric,
)
from app.models.orchestration import WorkflowRun
from app.models.rag import AnswerDecision
from app.models.usage import UsageRecord
from app.services import audit


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=None) if value.tzinfo else value


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _load(text: str | None, default):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- 001

def feedback(session: Session, message_id: str, *, rating: str, comment: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    if rating not in {"up", "down"}:
        raise ValidationError("评价只能是 up 或 down")
    message = session.get(ChatMessage, message_id)
    if not message or message.tenant_id != context.tenant_id:
        raise NotFound("消息不存在")
    row = session.scalars(
        select(MessageFeedback).where(
            MessageFeedback.tenant_id == context.tenant_id,
            MessageFeedback.message_id == message_id,
            MessageFeedback.user_id == (context.user_id or ""),
        )
    ).first()
    if row is None:
        row = MessageFeedback(
            id=new_id("mfb"), tenant_id=context.tenant_id, message_id=message_id,
            user_id=context.user_id or "",
        )
        session.add(row)
    row.rating = rating
    row.comment = str(comment or "")[:600]
    session.flush()
    audit.log(session, action="chat.feedback", target=message_id, detail={"rating": rating})
    return {"message_id": message_id, "rating": row.rating, "comment": row.comment}


# ---------------------------------------------------------------- 002

def record_span(session: Session, *, trace_id: str, name: str, status: str = "ok",
                started_at: datetime | None = None, finished_at: datetime | None = None,
                parent_id: str = "", attrs: dict | None = None, span_id: str = "") -> TraceSpan:
    context = require(session)
    trace_id = str(trace_id or "").strip()
    if not trace_id:
        raise ValidationError("trace_id 不能为空")
    if not str(name or "").strip():
        raise ValidationError("span 名称不能为空")
    duration = 0
    if started_at and finished_at:
        duration = max(0, int((_naive(finished_at) - _naive(started_at)).total_seconds() * 1000))
    row = TraceSpan(
        id=new_id("tsp"), tenant_id=context.tenant_id, trace_id=trace_id[:64],
        span_id=(span_id or new_id("sp"))[:64], parent_id=str(parent_id or "")[:64],
        name=str(name)[:80], status=str(status or "ok")[:16],
        started_at=started_at, finished_at=finished_at, duration_ms=duration,
        attrs=_dump(attrs or {}),
    )
    session.add(row)
    session.flush()
    return row


def ingest_span(session: Session, trace_id: str, payload: dict) -> dict:
    require_role(session, "member")
    row = record_span(
        session, trace_id=trace_id, name=str(payload.get("name") or "span"),
        status=str(payload.get("status") or "ok"), parent_id=str(payload.get("parent_id") or ""),
        span_id=str(payload.get("span_id") or ""), attrs=payload.get("attrs") or {},
    )
    return span_row(row)


def span_row(row: TraceSpan) -> dict:
    return {
        "trace_id": row.trace_id, "span_id": row.span_id, "parent_id": row.parent_id,
        "name": row.name, "status": row.status, "duration_ms": row.duration_ms,
        "attrs": _load(row.attrs, {}),
        "started_at": row.started_at.isoformat() if row.started_at else None,
    }


def get_trace(session: Session, trace_id: str) -> dict:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(
            select(TraceSpan)
            .where(TraceSpan.tenant_id == context.tenant_id, TraceSpan.trace_id == trace_id)
            .order_by(TraceSpan.created_at)
        )
    )
    if not rows:
        raise NotFound("没有该链路的记录")
    audit.log(session, action="trace.view", target=trace_id, detail={"spans": len(rows)})
    return {
        "trace_id": trace_id, "spans": [span_row(row) for row in rows],
        "total_ms": sum(row.duration_ms for row in rows),
        "errors": sum(1 for row in rows if row.status not in {"ok", "running"}),
    }


def list_traces(session: Session, limit: int = 50) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(
            select(TraceSpan).where(TraceSpan.tenant_id == context.tenant_id)
            .order_by(TraceSpan.created_at.desc())
        )
    )
    grouped: dict[str, list[TraceSpan]] = defaultdict(list)
    for row in rows:
        grouped[row.trace_id].append(row)
    items = [
        {
            "trace_id": trace_id, "spans": len(spans),
            "total_ms": sum(span.duration_ms for span in spans),
            "errors": sum(1 for span in spans if span.status not in {"ok", "running"}),
            "last_at": max(span.created_at for span in spans).isoformat(),
        }
        for trace_id, spans in grouped.items()
    ]
    items.sort(key=lambda item: item["last_at"], reverse=True)
    return items[: max(1, min(200, limit))]


# ---------------------------------------------------------------- 003

def retrieval_snapshot(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(select(AnswerDecision).where(AnswerDecision.tenant_id == context.tenant_id))
    )
    searches = len(rows)
    refused = sum(1 for row in rows if row.decision == "refuse")
    answered = searches - refused
    avg_score = round(sum(row.top_score for row in rows) / searches, 4) if searches else 0.0
    rate = round(refused / searches, 4) if searches else 0.0
    row = RetrievalMetric(
        id=new_id("rmet"), tenant_id=context.tenant_id, snapshot_at=_now(),
        searches=searches, answered=answered, refused=refused,
        avg_top_score=avg_score, refusal_rate=rate,
    )
    session.add(row)
    session.flush()
    audit.log(session, action="obs.retrieval.view", target="retrieval",
              detail={"searches": searches, "refused": refused})
    return {
        "searches": searches, "answered": answered, "refused": refused,
        "avg_top_score": avg_score, "refusal_rate": rate,
        "snapshot_at": row.snapshot_at.isoformat() if row.snapshot_at else None,
    }


# ---------------------------------------------------------------- 004

def feedback_overview(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    feedbacks = list(
        session.scalars(
            select(MessageFeedback).where(MessageFeedback.tenant_id == context.tenant_id)
            .order_by(MessageFeedback.created_at.desc())
        )
    )
    reviews = {
        row.message_id: row
        for row in session.scalars(
            select(AnswerFeedback).where(AnswerFeedback.tenant_id == context.tenant_id)
        )
    }
    items = []
    for row in feedbacks:
        message = session.get(ChatMessage, row.message_id)
        review = reviews.get(row.message_id)
        items.append(
            {
                "message_id": row.message_id, "rating": row.rating, "comment": row.comment,
                "content": (message.content[:300] if message else ""),
                "verdict": review.verdict if review else "unreviewed",
                "note": review.note if review else "",
                "reviewer": review.reviewer if review else "",
            }
        )
    return {
        "total": len(items),
        "down": sum(1 for item in items if item["rating"] == "down"),
        "unreviewed": sum(1 for item in items if item["verdict"] == "unreviewed"),
        "items": items,
    }


def review_answer(session: Session, message_id: str, *, verdict: str, note: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    if verdict not in {"correct", "incorrect"}:
        raise ValidationError("复核结论只能是 correct 或 incorrect")
    exists = session.scalars(
        select(MessageFeedback).where(
            MessageFeedback.tenant_id == context.tenant_id,
            MessageFeedback.message_id == message_id,
        )
    ).first()
    if not exists:
        raise NotFound("该消息还没有反馈")
    row = session.scalars(
        select(AnswerFeedback).where(
            AnswerFeedback.tenant_id == context.tenant_id,
            AnswerFeedback.message_id == message_id,
        )
    ).first()
    if row is None:
        row = AnswerFeedback(
            id=new_id("afb"), tenant_id=context.tenant_id, message_id=message_id
        )
        session.add(row)
    row.verdict = verdict
    row.note = str(note or "")[:600]
    row.reviewer = context.user_id or ""
    row.reviewed_at = _now()
    session.flush()
    audit.log(session, action="obs.feedback.review", target=message_id,
              detail={"verdict": verdict})
    return {"message_id": message_id, "verdict": verdict, "note": row.note}


# ---------------------------------------------------------------- 005

def model_usage(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(select(UsageRecord).where(UsageRecord.tenant_id == context.tenant_id))
    )
    buckets: dict[tuple[str, str], dict] = {}
    for row in rows:
        day = (row.created_at or _now()).date().isoformat()
        model = row.provider_model or row.channel or "unknown"
        bucket = buckets.setdefault((day, model), {"requests": 0, "tokens": 0, "failures": 0})
        bucket["requests"] += 1
        bucket["tokens"] += row.total_tokens
        if row.status not in {"ok", "success", "complete"}:
            bucket["failures"] += 1
    items = [
        {"day": day, "model": model, **values}
        for (day, model), values in sorted(buckets.items())
    ]
    for item in items:
        session.add(
            UsageBreakdown(
                id=new_id("ubd"), tenant_id=context.tenant_id, day=item["day"],
                model=item["model"], requests=item["requests"],
                tokens=item["tokens"], failures=item["failures"],
            )
        )
    session.flush()
    audit.log(session, action="obs.usage.view", target="model-usage",
              detail={"buckets": len(items)})
    return {"items": items, "total_tokens": sum(item["tokens"] for item in items)}


# ---------------------------------------------------------------- 006

def workflow_metrics(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(select(WorkflowRun).where(WorkflowRun.tenant_id == context.tenant_id))
    )
    buckets: dict[tuple[str, str], dict] = {}
    for row in rows:
        day = (row.created_at or _now()).date().isoformat()
        bucket = buckets.setdefault(
            (day, row.workflow_id), {"runs": 0, "succeeded": 0, "failed": 0, "duration": 0}
        )
        bucket["runs"] += 1
        if row.status == "succeeded":
            bucket["succeeded"] += 1
        elif row.status == "failed":
            bucket["failed"] += 1
        if row.finished_at and row.created_at:
            bucket["duration"] += max(
                0, int((_naive(row.finished_at) - _naive(row.created_at)).total_seconds() * 1000)
            )
    items = []
    for (day, workflow_id), values in sorted(buckets.items()):
        average = round(values["duration"] / max(1, values["runs"]), 1)
        items.append(
            {"day": day, "workflow_id": workflow_id, "runs": values["runs"],
             "succeeded": values["succeeded"], "failed": values["failed"],
             "avg_duration_ms": average}
        )
        session.add(
            WorkflowRunMetric(
                id=new_id("wrm"), tenant_id=context.tenant_id, day=day,
                workflow_id=workflow_id, runs=values["runs"],
                succeeded=values["succeeded"], failed=values["failed"],
                avg_duration_ms=average,
            )
        )
    session.flush()
    audit.log(session, action="obs.workflow.view", target="workflows",
              detail={"buckets": len(items)})
    return {"items": items}


# ---------------------------------------------------------------- 007

ALERT_METRICS = {"refusal_rate", "failed_runs", "failed_requests", "avg_latency_ms"}


def alert_row(row: AlertRule) -> dict:
    return {
        "key": row.key, "metric": row.metric, "comparator": row.comparator,
        "threshold": row.threshold, "window_minutes": row.window_minutes,
        "channel": row.channel, "enabled": row.enabled,
    }


def upsert_alert(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    key = str(payload.get("key") or "").strip()
    metric = str(payload.get("metric") or "").strip()
    comparator = str(payload.get("comparator") or ">")
    if not key:
        raise ValidationError("请填写告警标识")
    if metric not in ALERT_METRICS:
        raise ValidationError(f"指标只能是 {'/'.join(sorted(ALERT_METRICS))}")
    if comparator not in {">", ">=", "<", "<="}:
        raise ValidationError("比较符只能是 > >= < <=")
    window = int(payload["window_minutes"]) if payload.get("window_minutes") is not None else 60
    if window < 1:
        raise ValidationError("统计窗口至少 1 分钟")
    row = session.scalars(
        select(AlertRule).where(AlertRule.tenant_id == context.tenant_id, AlertRule.key == key)
    ).first()
    if row is None:
        row = AlertRule(id=new_id("arul"), tenant_id=context.tenant_id, key=key)
        session.add(row)
    row.metric = metric
    row.comparator = comparator
    row.threshold = float(payload.get("threshold") or 0)
    row.window_minutes = window
    row.channel = str(payload.get("channel") or "inbox")[:24]
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    audit.log(session, action="alert.rule.update", target=key,
              detail={"metric": metric, "threshold": row.threshold})
    return alert_row(row)


def list_alerts(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    rules = list(
        session.scalars(
            select(AlertRule).where(AlertRule.tenant_id == context.tenant_id)
            .order_by(AlertRule.key)
        )
    )
    events = list(
        session.scalars(
            select(AlertEvent).where(AlertEvent.tenant_id == context.tenant_id)
            .order_by(AlertEvent.created_at.desc())
        )
    )
    return {
        "rules": [alert_row(row) for row in rules],
        "events": [
            {"id": row.id, "rule_key": row.rule_key, "metric": row.metric,
             "value": row.value, "threshold": row.threshold, "status": row.status,
             "detail": row.detail, "acked_by": row.acked_by,
             "created_at": row.created_at.isoformat()}
            for row in events
        ],
    }


def _compare(value: float, comparator: str, threshold: float) -> bool:
    return {
        ">": value > threshold, ">=": value >= threshold,
        "<": value < threshold, "<=": value <= threshold,
    }[comparator]


def evaluate_alerts(session: Session, *, window_minutes: int | None = None) -> dict:
    require_role(session, "member")
    context = require(session)
    rules = list(
        session.scalars(
            select(AlertRule).where(
                AlertRule.tenant_id == context.tenant_id, AlertRule.enabled.is_(True)
            )
        )
    )
    if not rules:
        return {"triggered": [], "values": {}}
    since = _now() - timedelta(minutes=window_minutes or max(rule.window_minutes for rule in rules))
    decisions = list(
        session.scalars(
            select(AnswerDecision).where(
                AnswerDecision.tenant_id == context.tenant_id,
                AnswerDecision.created_at >= since,
            )
        )
    )
    usage = list(
        session.scalars(
            select(UsageRecord).where(
                UsageRecord.tenant_id == context.tenant_id, UsageRecord.created_at >= since
            )
        )
    )
    runs = list(
        session.scalars(
            select(WorkflowRun).where(
                WorkflowRun.tenant_id == context.tenant_id, WorkflowRun.created_at >= since
            )
        )
    )
    values = {
        "refusal_rate": round(
            sum(1 for row in decisions if row.decision == "refuse") / max(1, len(decisions)), 4
        ),
        "failed_runs": float(sum(1 for row in runs if row.status == "failed")),
        "failed_requests": float(
            sum(1 for row in usage if row.status not in {"ok", "success", "complete"})
        ),
        "avg_latency_ms": round(sum(row.latency_ms for row in usage) / max(1, len(usage)), 1),
    }
    triggered = []
    for rule in rules:
        value = values.get(rule.metric, 0.0)
        if not _compare(value, rule.comparator, rule.threshold):
            continue
        session.add(
            AlertEvent(
                id=new_id("aevt"), tenant_id=context.tenant_id, rule_key=rule.key,
                metric=rule.metric, value=value, threshold=rule.threshold, status="open",
                detail=f"{rule.metric}={value} {rule.comparator} {rule.threshold}",
            )
        )
        triggered.append({"rule": rule.key, "metric": rule.metric, "value": value})
    session.flush()
    return {"triggered": triggered, "values": values}


def ack_alert(session: Session, event_id: str) -> dict:
    require_role(session, "member")
    context = require(session)
    row = session.get(AlertEvent, event_id)
    if not row or row.tenant_id != context.tenant_id:
        raise NotFound("告警事件不存在")
    if row.status == "acked":
        raise Conflict("该告警已确认")
    row.status = "acked"
    row.acked_by = context.user_id or ""
    session.flush()
    return {"id": row.id, "status": row.status}


# ---------------------------------------------------------------- 008

def add_log(session: Session, *, level: str, source: str, message: str,
            trace_id: str = "", turn_id: str = "") -> None:
    context = require(session)
    session.add(
        LogEntry(
            id=new_id("log"), tenant_id=context.tenant_id, level=str(level or "info")[:8],
            source=str(source or "")[:64], message=str(message or "")[:4000],
            trace_id=str(trace_id or "")[:64], turn_id=str(turn_id or "")[:64],
        )
    )
    session.flush()


def query_logs(session: Session, *, keyword: str = "", level: str = "",
               trace_id: str = "", limit: int = 100) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(LogEntry).where(LogEntry.tenant_id == context.tenant_id)
    if keyword:
        stmt = stmt.where(LogEntry.message.like(f"%{keyword}%"))
    if level:
        stmt = stmt.where(LogEntry.level == level)
    if trace_id:
        stmt = stmt.where(LogEntry.trace_id == trace_id)
    rows = session.scalars(
        stmt.order_by(LogEntry.created_at.desc()).limit(max(1, min(500, limit)))
    )
    items = [
        {"id": row.id, "level": row.level, "source": row.source, "message": row.message,
         "trace_id": row.trace_id, "turn_id": row.turn_id,
         "at": row.created_at.isoformat()}
        for row in rows
    ]
    audit.log(session, action="log.query", target="logs",
              detail={"keyword": keyword, "level": level, "rows": len(items)})
    return items


def export_logs(session: Session, *, keyword: str = "", level: str = "") -> str:
    items = query_logs(session, keyword=keyword, level=level, limit=500)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["时间", "级别", "来源", "trace_id", "turn_id", "内容"])
    for item in items:
        writer.writerow([item["at"], item["level"], item["source"], item["trace_id"],
                         item["turn_id"], item["message"]])
    return "\ufeff" + buffer.getvalue()


# ---------------------------------------------------------------- 009

def upsert_subscription(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    name = str(payload.get("name") or "").strip()
    kind = str(payload.get("kind") or "weekly")
    if not name:
        raise ValidationError("请填写订阅名称")
    if kind not in {"daily", "weekly", "monthly"}:
        raise ValidationError("周期只能是 daily / weekly / monthly")
    recipients = [str(item) for item in payload.get("recipients") or []]
    row = session.scalars(
        select(ReportSubscription).where(
            ReportSubscription.tenant_id == context.tenant_id, ReportSubscription.name == name
        )
    ).first()
    if row is None:
        row = ReportSubscription(id=new_id("rsub"), tenant_id=context.tenant_id, name=name)
        session.add(row)
    row.kind = kind
    row.recipients = _dump(recipients)
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    audit.log(session, action="report.subscribe", target=name,
              detail={"kind": kind, "recipients": recipients})
    return {"name": name, "kind": kind, "recipients": recipients, "enabled": row.enabled}


def list_subscriptions(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(ReportSubscription).where(ReportSubscription.tenant_id == context.tenant_id)
        .order_by(ReportSubscription.name)
    )
    return [
        {"name": row.name, "kind": row.kind, "recipients": _load(row.recipients, []),
         "enabled": row.enabled}
        for row in rows
    ]


# ---------------------------------------------------------------- 010

def upsert_retention(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    data_type = str(payload.get("data_type") or "").strip()
    days = int(payload["days"]) if payload.get("days") is not None else 180
    action = str(payload.get("action") or "delete")
    if not data_type:
        raise ValidationError("请填写数据类型")
    if not 1 <= days <= 3650:
        raise ValidationError("保留天数需在 1 到 3650 之间")
    if action not in {"delete", "mask"}:
        raise ValidationError("处理方式只能是 delete 或 mask")
    row = session.scalars(
        select(RetentionPolicy).where(
            RetentionPolicy.tenant_id == context.tenant_id,
            RetentionPolicy.data_type == data_type,
        )
    ).first()
    if row is None:
        row = RetentionPolicy(
            id=new_id("rpol"), tenant_id=context.tenant_id, data_type=data_type
        )
        session.add(row)
    row.days = days
    row.action = action
    row.mask_fields = _dump(payload.get("mask_fields") or [])
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    audit.log(session, action="retention.policy.update", target=data_type,
              detail={"days": days, "action": action})
    return {"data_type": data_type, "days": days, "action": action,
            "mask_fields": _load(row.mask_fields, []), "enabled": row.enabled}


def list_retention(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(RetentionPolicy).where(RetentionPolicy.tenant_id == context.tenant_id)
        .order_by(RetentionPolicy.data_type)
    )
    return [
        {"data_type": row.data_type, "days": row.days, "action": row.action,
         "mask_fields": _load(row.mask_fields, []), "enabled": row.enabled}
        for row in rows
    ]
