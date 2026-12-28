"""Agent 调用客户端：优先走 DSH 运行时，运行时不可达时明确回落到模型网关。"""

from __future__ import annotations

import json
from dataclasses import dataclass

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.tenant_context import require
from app.services import model_gateway
from app.services.runtime_endpoint import resolve_runtime_endpoint


@dataclass
class TurnResult:
    reply: str
    executor: str
    session_id: str | None = None
    note: str = ""
    # 运行时地址来源：shared / dedicated / fallback，供响应与诊断展示
    endpoint_source: str = "shared"
    endpoint_note: str = ""


class RuntimeTurnError(Exception):
    """运行时对这一次回合的确定性答复（拒绝或中止）。

    这类结果**不能**走网关回落：回落会绕过租户并发闸门、超时与输出上限，
    把「明确的中止」变成「看起来正常的回答」。中间调和 connectivity 失败
    必须分开对待。
    """

    code = "runtime_error"

    def __init__(self, message: str, *, detail: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail or {}


class TenantBusyError(RuntimeTurnError):
    code = "tenant_busy"


class TurnTimeoutError(RuntimeTurnError):
    code = "turn_timeout"


class OutputLimitError(RuntimeTurnError):
    code = "output_limit_exceeded"


def _error_payload(response: httpx.Response) -> dict:
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return {}
    error = payload.get("error") if isinstance(payload, dict) else None
    return error if isinstance(error, dict) else {}


def _definitive_turn_error(response: httpx.Response) -> RuntimeTurnError | None:
    """把运行时的终态信号翻成异常；普通 5xx 返回 None，仍走回落。"""

    error = _error_payload(response)
    code = str(error.get("code") or "")
    detail = error.get("detail") if isinstance(error.get("detail"), dict) else {}
    message = str(error.get("message") or f"运行时返回 {response.status_code}")
    if response.status_code == 429 or code == "tenant_busy":
        return TenantBusyError(message, detail=detail)
    if response.status_code == 504 or code == "turn_timeout":
        return TurnTimeoutError(message, detail=detail)
    if code == "output_limit_exceeded":
        return OutputLimitError(message, detail=detail)
    return None


def run_turn(
    session: Session,
    prompt: str,
    *,
    agent_key: str = "default",
    title: str = "任务执行",
    turn_id: str | None = None,
    chat_session_id: str | None = None,
) -> TurnResult:
    """跑一轮：优先 DSH 运行时（含其会话落盘），失败则回落到网关并标注。"""

    settings = get_settings()
    context = require(session)
    endpoint = resolve_runtime_endpoint(session, tenant_id=context.tenant_id)
    base = endpoint.url.rstrip("/")
    token = settings.internal_service_token

    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            created = client.post(
                f"{base}/sessions",
                headers={"x-internal-token": token},
                json={
                    "tenant_id": context.tenant_id,
                    "user_id": context.user_id or "",
                    "title": title,
                    "agent_key": agent_key,
                },
            )
            created.raise_for_status()
            session_id = created.json()["id"]
            turn = client.post(
                f"{base}/sessions/{session_id}/turns",
                headers={"x-internal-token": token},
                json={
                    "tenant_id": context.tenant_id,
                    "user_id": context.user_id or "",
                    "content": prompt,
                    "stream": False,
                    # 回合权威 ID：运行时在事件与心跳里原样带回，便于两侧对齐同一次执行
                    "turn_id": turn_id or "",
                    # 平台任务号：模型网关用它归集任务级用量与费用
                    "chat_session_id": chat_session_id or "",
                },
            )
            if turn.status_code >= 400:
                definitive = _definitive_turn_error(turn)
                if definitive is not None:
                    raise definitive
            turn.raise_for_status()
            payload = turn.json()
            reply = str(payload.get("reply") or "")
            if reply:
                return TurnResult(
                    reply=reply,
                    executor="runtime",
                    session_id=session_id,
                    endpoint_source=endpoint.source,
                    endpoint_note=endpoint.note,
                )
            note = "运行时返回空回复"
    except RuntimeTurnError:
        raise
    except Exception as exc:  # noqa: BLE001 - 运行时不可用属于可降级情况
        note = f"运行时不可用（{exc.__class__.__name__}）"

    result = model_gateway.complete(
        session,
        [
            {"role": "system", "content": "你是企业 Agent，请按要求完成下面这一步任务。"},
            {"role": "user", "content": prompt},
        ],
        agent_key=agent_key,
        user_id=context.user_id,
        chat_session_id=chat_session_id,
    )
    return TurnResult(
        reply=str(result["reply"]),
        executor="gateway-fallback",
        note=f"{note}，已回落到平台模型网关",
        endpoint_source=endpoint.source,
        endpoint_note=endpoint.note,
    )


def runtime_health(session: Session | None = None, *, tenant_id: str | None = None) -> dict:
    """探活。带 session 时按该租户实际使用的地址探，不再一律探共享池。"""

    settings = get_settings()
    if session is not None:
        endpoint = resolve_runtime_endpoint(session, tenant_id=tenant_id)
        base = endpoint.url.rstrip("/")
        public = endpoint.public()
    else:
        base = str(settings.runtime_url or "").rstrip("/")
        public = {"source": "shared", "is_dedicated": False, "dedicated_configured": False, "note": ""}
    try:
        with httpx.Client(timeout=5) as client:
            response = client.get(
                f"{base}/healthz",
                headers={"x-internal-token": settings.internal_service_token},
            )
        return {
            "reachable": response.status_code == 200,
            "detail": response.text[:400],
            "endpoint": public,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "reachable": False,
            "detail": f"{exc.__class__.__name__}: {exc}",
            "endpoint": public,
        }
