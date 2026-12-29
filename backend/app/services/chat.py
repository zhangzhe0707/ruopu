"""对话链路：会话、消息、引用回显、工具事件与通道标识。"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, Conflict, NotFound, QuotaExceeded, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.conversation import ChatMessage, ChatSession
from app.services import (
    agent_client,
    audit,
    extensions,
    knowledge,
    observability,
    quota,
    rag as rag_service,
    runtime_turns as turn_service,
)
from app.services.runtime_endpoint import resolve_runtime_endpoint

_inflight: dict[str, dict] = {}
_lock = threading.Lock()
# 单独抽出便于测试替换：请求截止时间只看「从进入到进入模型前」经过了多少秒。
_monotonic = time.monotonic


class _RequestDeadlineExceeded(Exception):
    """请求在进入模型调用前已超过等待上限：不调用模型，直接落 failed。

    典型场景：数据库被冻结，请求卡在检索/写库上直到恢复；这时客户端早已超时
    放弃，再调用模型只会白烧 token、占住并发，结果也没有人接收。
    """

    def __init__(self, waited: float, deadline: float) -> None:
        self.waited = waited
        self.deadline = deadline
        super().__init__(
            f"请求在调用模型前已等待 {waited:.0f} 秒，超过 {deadline:.0f} 秒上限；"
            "客户端可能已超时放弃，本轮未执行"
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_session(session: Session, *, title: str = "新对话", agent_key: str = "default") -> ChatSession:
    require_role(session, "member")
    context = require(session)
    row = ChatSession(
        id=new_id("chs"),
        tenant_id=context.tenant_id,
        user_id=context.user_id or "",
        title=(title or "新对话")[:160],
        agent_key=agent_key or "default",
        status="active",
        last_active_at=_now(),
    )
    session.add(row)
    session.flush()
    return row


def session_row(
    row: ChatSession,
    *,
    message_count: int = 0,
    last_reply_status: str = "",
    usage: dict | None = None,
) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "agent_key": row.agent_key,
        "status": row.status,
        "channel": row.last_channel,
        "message_count": message_count,
        # 会话 status 只表示「没被取消」，创建后一直是 active。
        # 任务真实进度看最后一轮：没有这个字段，前端只能把每个任务都显示成「进行中」。
        "last_reply_status": last_reply_status,
        "usage": usage or quota.empty_session_usage(),
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def list_sessions(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(
            select(ChatSession)
            .where(ChatSession.tenant_id == context.tenant_id, ChatSession.user_id == (context.user_id or ""))
            .order_by(ChatSession.updated_at.desc())
        )
    )
    counts = dict(
        session.execute(
            select(ChatMessage.session_id, func.count())
            .where(ChatMessage.tenant_id == context.tenant_id)
            .group_by(ChatMessage.session_id)
        ).all()
    )
    ids = [row.id for row in rows]
    usage_map = quota.session_usage_map(session, ids)
    last_reply: dict[str, tuple[int, str]] = {}
    if ids:
        # 一次查出所有会话的最后一条消息，避免前端为每个任务再请求一次详情。
        for sid, seq, status, role in session.execute(
            select(ChatMessage.session_id, ChatMessage.seq, ChatMessage.status, ChatMessage.role)
            .where(ChatMessage.tenant_id == context.tenant_id, ChatMessage.session_id.in_(ids))
        ).all():
            current = last_reply.get(sid)
            if current is None or int(seq) > current[0]:
                last_reply[sid] = (int(seq), status if role == "assistant" else "")
    return [
        session_row(
            row,
            message_count=int(counts.get(row.id, 0)),
            last_reply_status=last_reply.get(row.id, (0, ""))[1],
            usage=usage_map.get(row.id),
        )
        for row in rows
    ]


def get_session(session: Session, chat_id: str) -> ChatSession:
    context = require(session)
    row = session.scalars(
        select(ChatSession).where(
            ChatSession.id == str(chat_id),
            ChatSession.tenant_id == context.tenant_id,
            ChatSession.user_id == (context.user_id or ""),
        )
    ).first()
    if not row:
        raise NotFound("会话不存在")
    return row


def _message_row(row: ChatMessage) -> dict:
    return {
        "id": row.id,
        "seq": row.seq,
        "role": row.role,
        "content": row.content,
        "channel": row.channel,
        "transport": row.transport,
        "citations": json.loads(row.citations or "[]"),
        "tool_events": json.loads(row.tool_events or "[]"),
        "status": row.status,
        "error": row.error,
        "created_at": row.created_at.isoformat(),
    }


def session_detail(session: Session, chat_id: str) -> dict:
    row = get_session(session, chat_id)
    messages = list(
        session.scalars(
            select(ChatMessage).where(ChatMessage.session_id == row.id).order_by(ChatMessage.seq)
        )
    )
    usage = quota.session_usage_map(session, [row.id]).get(row.id)
    return {
        **session_row(row, message_count=len(messages), usage=usage),
        "messages": [_message_row(m) for m in messages],
    }


def events_after(session: Session, chat_id: str, after_seq: int = 0) -> list[dict]:
    row = get_session(session, chat_id)
    messages = session.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == row.id, ChatMessage.seq > int(after_seq))
        .order_by(ChatMessage.seq)
    )
    return [_message_row(m) for m in messages]


def _next_seq(session: Session, chat_id: str) -> int:
    current = session.scalar(select(func.max(ChatMessage.seq)).where(ChatMessage.session_id == chat_id))
    return int(current or 0) + 1


def resolve_channel(transport: str) -> str:
    """通道标识：stub（未配置真实模型）/ dsh（DSH 内核）/ fallback（直连兜底）。"""

    settings = get_settings()
    if not settings.llm_configured:
        return "stub"
    return "dsh" if transport == "runtime" else "fallback"


def send_message(
    session: Session,
    chat_id: str,
    content: str,
    *,
    use_knowledge: bool = True,
    top_k: int = 3,
    request_started: float | None = None,
) -> dict:
    # 截止时间起点：优先用 HTTP 入口记录的单调时钟（包含鉴权、会话读取等
    # 前置查询的等待）；直接调用服务层（测试/脚本）时退化为进入本函数的时刻。
    started_at = _monotonic() if request_started is None else float(request_started)
    require_role(session, "member")
    context = require(session)
    chat = get_session(session, chat_id)
    if chat.status == "cancelled":
        raise Conflict("会话已取消，请新建会话")
    text = str(content or "").strip()
    if not text:
        raise ValidationError("content 不能为空")
    # 没有上限时 2 万字消息会被照单送入模型：单次成本可达数万 token，
    # 也可以被拿来当免费的批量推理入口。上限做成配置项，便于按客户模型调整。
    limit = max(200, int(get_settings().max_message_chars))
    if len(text) > limit:
        raise ValidationError(f"消息过长：最多 {limit} 字符，当前 {len(text)} 字符")
    turn_started = datetime.now(timezone.utc)

    with _lock:
        if chat.id in _inflight:
            raise Conflict("该会话已有回合在执行")
        _inflight[chat.id] = {"cancelled": False}

    citations: list[dict] = []
    prompt = text
    try:
        if use_knowledge:
            result = knowledge.search(session, text, top_k=top_k)
            citations = [
                {
                    "title": hit["title"],
                    "citation": hit["citation"],
                    "snippet": hit["snippet"],
                    "document_id": hit["document_id"],
                    "channel": result["channel"],
                }
                for hit in result["hits"]
            ]
            if citations:
                # 用完整分块正文，不能用 snippet：snippet 是为界面展示截断的 320 字符，
                # 再切 180 会把条款结论切掉。实测表现为模型回答「资料里没有这个数字」——
                # 检索明明命中了，却被上下文裁剪伪装成资料缺失。
                bundle = rag_service.assemble_context(
                    session, result["hits"], token_budget=2000, session_id=chat.id
                )
                prompt = (
                    f"{text}\n\n【可引用资料】\n{bundle['text']}\n\n"
                    "请只依据以上资料回答，资料不足时直接回答「知识库中没有相关信息」，"
                    "不要使用资料之外的知识。"
                )

        seq = _next_seq(session, chat.id)
        # 本租户实际打到的运行时来源：shared / dedicated / fallback
        endpoint = resolve_runtime_endpoint(session, tenant_id=chat.tenant_id)
        # 权威回合记录与用户消息同一次 commit：即使后端在随后立刻死掉，
        # 库里也留着「这一轮确实开始过」的凭据，可被对账流程认领。
        turn_row = turn_service.start(
            session,
            tenant_id=chat.tenant_id,
            session_id=chat.id,
            user_id=context.user_id or "",
        )
        user_message = ChatMessage(
            id=new_id("msg"),
            tenant_id=chat.tenant_id,
            session_id=chat.id,
            seq=seq,
            role="user",
            content=text,
            channel="",
            transport="",
            citations=json.dumps(citations, ensure_ascii=False),
            status="pending",
        )
        session.add(user_message)
        session.flush()
        session.commit()

        try:
            turn_service.mark_running(session, turn_row.turn_id, tenant_id=chat.tenant_id)
            session.commit()

            # 先声明再赋值：只有对应分支才会写入，成功路径上两者都应为 None
            busy_error: agent_client.TenantBusyError | None = None
            overflow_error: agent_client.OutputLimitError | None = None
            quota_error: QuotaExceeded | None = None
            try:
                # 请求截止时间：进入模型调用前先看这一请求已经等了多久。数据库被冻结
                # 时请求会卡在检索/写库上直到恢复，客户端早已超时放弃——此时不再调用模型。
                deadline_seconds = float(get_settings().chat_turn_deadline_seconds)
                waited = _monotonic() - started_at
                if deadline_seconds > 0 and waited > deadline_seconds:
                    raise _RequestDeadlineExceeded(waited, deadline_seconds)
                turn = agent_client.run_turn(
                    session,
                    prompt,
                    agent_key=chat.agent_key,
                    title=chat.title,
                    turn_id=turn_row.turn_id,
                    chat_session_id=chat.id,
                )
                transport = turn.executor
                reply = turn.reply
                status = "complete"
                # 回落不是正常路径：把原因写进 error，让前端与审计都能看出这次没有走 DSH
                error = (
                    f"未走 DSH，已回落平台模型网关：{turn.note}"
                    if turn.executor != "runtime" and turn.note
                    else ""
                )
                # 独享租户没有专属实例时，这一轮其实在共享池执行：
                # 必须让调用方看见，不能让界面暗示隔离已生效
                if not error and endpoint.source == "fallback":
                    error = endpoint.note
            except agent_client.TenantBusyError as exc:
                # 并发闸门拒绝：这一轮没有执行，落 failed 后直接给调用方 429
                transport = "runtime"
                reply = ""
                error = str(exc)
                status = "failed"
                busy_error = exc
            except QuotaExceeded as exc:
                # 额度拒绝也是「这一轮没有执行」，语义上与并发闸门同级：
                # 必须映射成 HTTP 429。之前它落进通用异常分支，接口返回 200 +
                # turn_status=failed，只看状态码的调用方会把拒绝当成功（DEF-05）。
                transport = "fallback"
                reply = ""
                error = str(exc)
                status = "failed"
                quota_error = exc
            except agent_client.TurnTimeoutError as exc:
                transport = "runtime"
                reply = ""
                error = f"回合超过时限被中止：{exc}"
                status = "cancelled"
            except _RequestDeadlineExceeded as exc:
                transport = "runtime"
                reply = ""
                error = str(exc)
                status = "failed"
            except agent_client.OutputLimitError as exc:
                transport = "runtime"
                reply = ""
                error = f"输出超过上限被中止：{exc}"
                status = "failed"
                overflow_error = exc
            except Exception as exc:  # noqa: BLE001
                transport = "fallback"
                reply = ""
                error = str(exc)[:600]
                status = "failed"

            if busy_error is not None:
                # 未被执行的回合：终态落 failed，用户消息同步 failed，然后抛 429。
                # 不写 assistant 占位消息——这一轮根本没开始，前端按错误提示重试即可。
                turn_service.finish(
                    session,
                    turn_row.turn_id,
                    tenant_id=chat.tenant_id,
                    status="failed",
                    error=str(busy_error)[:600],
                )
                user_message.status = "failed"
                audit.log(
                    session,
                    action="chat.turn.rejected",
                    target=chat.id,
                    status="denied",
                    detail={"code": busy_error.code, **(busy_error.detail or {})},
                )
                session.commit()
                raise QuotaExceeded(str(busy_error), code=busy_error.code, detail=busy_error.detail)

            if overflow_error is not None:
                audit.log(
                    session,
                    action="chat.turn.output_limit",
                    target=chat.id,
                    status="failed",
                    detail={"code": overflow_error.code, **(overflow_error.detail or {})},
                )

            if quota_error is not None:
                # 与并发闸门一致：终态落 failed、用户消息同步 failed，不写 assistant
                # 占位消息（这一轮没有产生任何模型输出），然后以 429 交给调用方。
                turn_service.finish(
                    session,
                    turn_row.turn_id,
                    tenant_id=chat.tenant_id,
                    status="failed",
                    error=str(quota_error)[:600],
                )
                user_message.status = "failed"
                audit.log(
                    session,
                    action="chat.turn.quota_rejected",
                    target=chat.id,
                    status="denied",
                    detail={"code": quota_error.code, **(quota_error.detail or {})},
                )
                session.commit()
                raise quota_error

            with _lock:
                cancelled = bool(_inflight.get(chat.id, {}).get("cancelled"))
            if cancelled:
                status = "cancelled"
                reply = reply or ""
                error = error or "回合被取消"

            channel = resolve_channel(transport)
            assistant = ChatMessage(
                id=new_id("msg"),
                tenant_id=chat.tenant_id,
                session_id=chat.id,
                seq=seq + 1,
                role="assistant",
                content=reply,
                channel=channel,
                transport=transport,
                citations=json.dumps(citations, ensure_ascii=False),
                tool_events="[]",
                status=status,
                error=error,
            )
            session.add(assistant)
            chat.last_channel = channel
            chat.last_active_at = _now()

            turn_status = "completed" if status == "complete" else status
            turn_service.finish(
                session,
                turn_row.turn_id,
                tenant_id=chat.tenant_id,
                status=turn_status,
                error=error,
            )
            # 用户消息的 pending 只表示「回合在飞」；回合终结后跟随结果落定，
            # 若一直停在 pending，就只可能是崩溃遗留，正是对账要识别的信号。
            user_message.status = "complete" if turn_status == "completed" else turn_status
            session.flush()
            audit.log(
                session,
                action="chat.turn",
                target=chat.id,
                status=status,
                detail={
                    "channel": channel,
                    "transport": transport,
                    "citations": len(citations),
                    "turn_id": turn_row.turn_id,
                    "runtime_endpoint": endpoint.source,
                },
            )
            # 观测失败不能影响业务
            try:
                observability.record_span(
                    session,
                    trace_id=turn_row.turn_id,
                    name="chat.turn",
                    status="ok" if turn_status == "completed" else turn_status,
                    started_at=turn_started,
                    finished_at=datetime.now(timezone.utc),
                    attrs={
                        "session_id": chat.id,
                        "message_id": assistant.id,
                        "channel": channel,
                        "transport": transport,
                    },
                )
                observability.add_log(
                    session,
                    level="info" if turn_status == "completed" else "warn",
                    source="chat.turn",
                    message=f"回合结束：{turn_status}",
                    trace_id=turn_row.turn_id,
                    turn_id=turn_row.turn_id,
                )
            except Exception:  # noqa: BLE001
                pass
            session.commit()
            usage = quota.session_usage_map(session, [chat.id]).get(chat.id)
            return {
                "session_id": chat.id,
                "turn_id": turn_row.turn_id,
                "turn_status": turn_status,
                "runtime_endpoint": endpoint.public(),
                "channel": channel,
                "transport": transport,
                "status": status,
                "citations": citations,
                "usage": usage,
                "messages": [_message_row(user_message), _message_row(assistant)],
            }
        except AppError:
            # 业务异常（例如并发上限）已在上面落好终态，直接上抛，不再二次改写
            raise
        except Exception:
            # 未预期异常（例如标记 running 时数据库报错）：尽力把回合落成 failed，
            # 不让它留在 pending 里冒充「还在跑」。
            try:
                turn_service.finish(
                    session,
                    turn_row.turn_id,
                    tenant_id=chat.tenant_id,
                    status="failed",
                    error="回合执行中断",
                )
                session.commit()
            except Exception:  # noqa: BLE001
                session.rollback()
            raise
    finally:
        with _lock:
            _inflight.pop(chat.id, None)


def cancel(session: Session, chat_id: str) -> dict:
    require_role(session, "member")
    chat = get_session(session, chat_id)
    with _lock:
        entry = _inflight.get(chat.id)
        if entry is not None:
            entry["cancelled"] = True
            return {"cancelled": True, "session_id": chat.id, "note": "已标记取消，当前回合结束后不会再追加结果"}
    chat.status = "cancelled"
    session.flush()
    audit.log(session, action="chat.cancel", target=chat.id, detail="空闲会话被取消")
    return {"cancelled": False, "session_id": chat.id, "note": "当前没有进行中的回合，会话已标记为取消"}


def invoke_tool(session: Session, chat_id: str, key: str, arguments: dict) -> dict:
    require_role(session, "member")
    chat = get_session(session, chat_id)
    result = extensions.invoke(session, key, arguments)
    event = {
        "tool": key,
        "status": result.get("status"),
        "approval_id": result.get("approval_id"),
        "tool_call_id": result.get("tool_call_id"),
    }
    seq = _next_seq(session, chat.id)
    session.add(
        ChatMessage(
            id=new_id("msg"),
            tenant_id=chat.tenant_id,
            session_id=chat.id,
            seq=seq,
            role="tool",
            content=json.dumps(result, ensure_ascii=False)[:4000],
            channel=resolve_channel("runtime"),
            transport="tool",
            tool_events=json.dumps([event], ensure_ascii=False),
            status="awaiting_approval" if result.get("status") == "pending_approval" else "complete",
        )
    )
    chat.last_active_at = _now()
    session.flush()
    return {"event": event, **result}


def resume_after_approval(session: Session, chat_id: str, approval_id: str, decision: str = "approved") -> dict:
    require_role(session, "admin")
    chat = get_session(session, chat_id)
    result = extensions.decide(session, approval_id, decision)
    seq = _next_seq(session, chat.id)
    session.add(
        ChatMessage(
            id=new_id("msg"),
            tenant_id=chat.tenant_id,
            session_id=chat.id,
            seq=seq,
            role="tool",
            content=json.dumps(result, ensure_ascii=False)[:4000],
            channel=resolve_channel("runtime"),
            transport="tool",
            tool_events=json.dumps(
                [{"tool": result.get("skill_key"), "status": result.get("status"), "approval_id": approval_id}],
                ensure_ascii=False,
            ),
            status="complete" if result.get("status") == "executed" else result.get("status", "complete"),
        )
    )
    chat.last_active_at = _now()
    session.flush()
    return result
