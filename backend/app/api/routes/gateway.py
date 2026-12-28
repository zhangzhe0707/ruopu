"""模型网关路由：内部流式通道、直连诊断通道、探活与用量。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.config import get_settings
from app.core.errors import Unauthorized
from app.core.tenant_context import TenantContext, attach, detach
from app.models.tenant import Tenant
from app.services import model_gateway, usage as usage_service

router = APIRouter()


class MessageIn(BaseModel):
    role: str = "user"
    content: str = ""


class StreamIn(BaseModel):
    messages: list[MessageIn] = Field(default_factory=list)
    agent_key: str = "default"
    session_id: str | None = None
    chat_session_id: str | None = None
    temperature: float = 0.2


class DirectIn(BaseModel):
    messages: list[MessageIn] = Field(default_factory=list)


def _require_internal(token: str | None) -> None:
    expected = get_settings().internal_service_token
    if not token or token != expected:
        raise Unauthorized("内部服务令牌无效")


@router.post("/internal/model/stream")
def internal_stream(
    payload: StreamIn,
    session: Session = Depends(db_session),
    x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
):
    """agent-runtime 的 LlmAdapter 调用入口：按租户解析密钥并流式转发。"""

    _require_internal(x_internal_token)
    if not x_tenant_id:
        raise Unauthorized("缺少 X-Tenant-Id")
    ctx = TenantContext(tenant_id=x_tenant_id, user_id=x_user_id, role="member", via="internal")
    attach(session, ctx)
    # 先绑定再校验：租户 id 来自内部令牌保护的头，可信；而 tenants 表在开启
    # 行级安全后按 id 过滤，没绑定前查它必然为空，会把正常请求判成「租户不存在」。
    if session.get(Tenant, x_tenant_id) is None:
        detach(session)
        raise Unauthorized("租户不存在或不可用")
    messages = [m.model_dump() for m in payload.messages]

    def generator():
        try:
            for chunk in model_gateway.stream_events(
                session,
                messages,
                agent_key=payload.agent_key,
                session_id=payload.session_id,
                chat_session_id=payload.chat_session_id,
                user_id=x_user_id,
                temperature=payload.temperature,
            ):
                yield chunk
            session.commit()
        except Exception as exc:  # noqa: BLE001 - 以事件形式回传，便于前端展示
            session.rollback()
            yield json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False) + "\n"
        finally:
            detach(session)

    return StreamingResponse(generator(), media_type="application/x-ndjson")


@router.get("/diagnostics/model")
def model_diagnostics(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    channel = model_gateway.resolve_channel(session)
    from app.services import agent_client
    from app.services.runtime_endpoint import resolve_runtime_endpoint

    endpoint = resolve_runtime_endpoint(session, tenant_id=principal.tenant.id)
    return {
        "channel": channel.public(),
        "note": "gateway 通道由 agent-runtime 的 LlmAdapter 使用；stub 表示未配置真实模型",
        # 只读：当前租户实际使用的运行时地址来源（不回显内网地址）
        "runtime_endpoint": endpoint.public(),
        "runtime_health": agent_client.runtime_health(session, tenant_id=principal.tenant.id),
        "direct_channel": {
            "available": bool(get_settings().llm_configured),
            "note": "直连通道仅用于诊断对照，不是 Agent 内核路径",
        },
    }


@router.post("/diagnostics/model/probe")
def model_probe(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = model_gateway.probe(session)
    session.commit()
    return result


@router.post("/diagnostics/model/direct")
def model_direct(
    payload: DirectIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """直连 OpenAI 兼容端点：绕过 DSH，仅用于对照排查。"""

    return model_gateway.direct_complete([m.model_dump() for m in payload.messages])


@router.get("/usage/summary")
def usage_summary(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return usage_service.summary(session)
