"""平台模型网关：渠道解析、配额预检、上游调用、流式转发、计量。

三条通道：
- tenant：租户自带配置（密钥优先用库里的加密凭据，其次读登记的环境变量名；
  明文永不落库、永不回显）
- platform：平台级 .env（LLM_BASE_URL / LLM_API_KEY / LLM_MODEL）
- stub：确定性桩，不联网、输出可预测，用于离线链路与自动化测试
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Iterable, Iterator

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import credentials
from app.core.config import get_settings
from app.core.errors import QuotaExceeded, UpstreamError, ValidationError
from app.core.tenant_context import tenant_id
from app.models.usage import TenantModelConfig
from app.services import usage as usage_service

logger = logging.getLogger("ruopu.gateway")

STUB_MARKER = "[stub]"


@dataclass(frozen=True)
class Channel:
    kind: str  # tenant | platform | stub
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    embedding_model: str = ""
    reason: str = ""

    @property
    def configured(self) -> bool:
        return self.kind != "stub"

    def public(self) -> dict:
        return {
            "kind": self.kind,
            "model": self.model,
            "base_url": self.base_url,
            "configured": self.configured,
            "reason": self.reason,
        }


def _tenant_config(session: Session) -> TenantModelConfig | None:
    current = tenant_id(session)
    stmt = select(TenantModelConfig).where(
        TenantModelConfig.tenant_id == current, TenantModelConfig.enabled.is_(True)
    )
    return session.scalars(stmt).first()


def resolve_channel(session: Session) -> Channel:
    """按 租户覆盖 → 平台默认 → 桩 的顺序解析渠道。"""

    settings = get_settings()
    tenant_cfg = _tenant_config(session)
    if tenant_cfg and tenant_cfg.base_url and tenant_cfg.model:
        secret = ""
        # 优先用库里的加密凭据（自助录入，不需要改 compose 重启），
        # 其次才回落到「环境变量名」这条老路径（兼容既有部署）。
        if tenant_cfg.secret_ciphertext:
            try:
                secret = credentials.decrypt_secret(tenant_cfg.secret_ciphertext)
            except credentials.CredentialError:
                logger.exception("租户模型凭据解密失败，回落环境变量或平台通道")
                secret = ""
        if not secret and tenant_cfg.api_key_env:
            secret = os.environ.get(tenant_cfg.api_key_env, "").strip()
        if secret:
            return Channel(
                kind="tenant",
                base_url=tenant_cfg.base_url.rstrip("/"),
                api_key=secret,
                model=tenant_cfg.model,
                embedding_model=tenant_cfg.embedding_model,
            )

    if settings.llm_configured:
        return Channel(
            kind="platform",
            base_url=settings.llm_base_url.rstrip("/"),
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            embedding_model=settings.llm_embedding_model,
        )

    return Channel(kind="stub", model="ruopu-stub", reason="未配置 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL")


def preflight(session: Session) -> None:
    """配额预检：超限直接拒绝，不产生任何上游请求。"""

    from app.core.tenant_context import current as current_context
    from app.services import quota as quota_service

    limit, rpm = usage_service.tenant_limits(session)
    if limit and usage_service.monthly_total(session) >= limit:
        raise QuotaExceeded(
            f"本月 token 配额已用尽（{usage_service.monthly_total(session)}/{limit}），请联系管理员调整上限"
        )
    if rpm and usage_service.recent_requests(session) >= rpm:
        raise QuotaExceeded(f"超过每分钟请求上限（{rpm} RPM），请稍后重试")

    context = current_context(session)
    if context and context.user_id:
        member_limit = quota_service.member_limit(session, context.user_id)
        if member_limit:
            used = quota_service.member_usage(session, context.user_id)
            if used >= member_limit:
                raise QuotaExceeded(f"成员月度额度已用尽（{used}/{member_limit} tokens），请联系管理员提高额度")


def estimate_tokens(text: str) -> int:
    """粗略估算：中文按字符、英文按 4 字符 ≈ 1 token。"""

    value = str(text or "")
    if not value:
        return 0
    ascii_chars = sum(1 for ch in value if ord(ch) < 128)
    other = len(value) - ascii_chars
    return max(1, int(ascii_chars / 4) + other)


def _normalize_messages(messages: Iterable[dict]) -> list[dict]:
    normalized = []
    for item in messages:
        role = str(item.get("role") or "user")
        if role not in {"system", "user", "assistant", "tool"}:
            role = "user"
        content = item.get("content")
        if isinstance(content, list):
            content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        normalized.append({"role": role, "content": str(content or "")})
    if not normalized:
        raise ValidationError("messages 不能为空")
    return normalized


def stub_reply(messages: list[dict]) -> str:
    """确定性桩输出：同样输入必得同样输出，且显式标注来源。"""

    last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    digest = abs(hash(last_user)) % 10_000
    return (
        f"{STUB_MARKER} 桩模型响应（未调用真实模型）。"
        f"收到 {len(messages)} 条消息，最后一条用户输入长度 {len(last_user)} 字符，"
        f"指纹 {digest:04d}。"
    )


def _upstream_url(channel: Channel) -> str:
    base = channel.base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _breaker_block(channel: Channel, session: Session) -> str:
    """模型处于熔断状态时返回可读原因，否则返回空串。

    熔断记录在调用链上自动维护（成功清零、失败累加），这里只负责「别再打过去」。
    """

    if channel.kind == "stub":
        return ""
    try:
        from app.services import governance

        if governance.breaker_state(session, channel.model) == "open":
            return (
                f"模型「{channel.model}」处于熔断状态（连续失败达到阈值），"
                "请稍后重试或由管理员在连接诊断里重置"
            )
    except Exception:  # noqa: BLE001
        logger.exception("读取熔断状态失败，按未熔断处理")
    return ""


def _breaker_note(session: Session, channel: Channel, ok: bool, detail: str = "") -> None:
    """把这次调用的成败记进熔断器。记账失败不能影响本次调用结果。"""

    if channel.kind == "stub":
        return
    try:
        from app.services import governance

        if ok:
            governance.record_success(session, channel.model)
        else:
            governance.record_failure(session, channel.model, detail)
    except Exception:  # noqa: BLE001
        logger.exception("熔断记账失败（不影响本次调用结果）")


def complete(
    session: Session,
    messages: Iterable[dict],
    *,
    agent_key: str = "default",
    session_id: str | None = None,
    chat_session_id: str | None = None,
    user_id: str | None = None,
    temperature: float = 0.2,
    max_tokens: int | None = None,
) -> dict:
    """非流式一轮调用。返回 {reply, channel, usage}。"""

    preflight(session)
    channel = resolve_channel(session)
    normalized = _normalize_messages(messages)
    started = time.monotonic()

    blocked = _breaker_block(channel, session)
    if blocked:
        raise UpstreamError(blocked)

    if channel.kind == "stub":
        reply = stub_reply(normalized)
        prompt_tokens = sum(estimate_tokens(m["content"]) for m in normalized)
        completion_tokens = estimate_tokens(reply)
        usage_service.record(
            session,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            channel="stub",
            agent_key=agent_key,
            session_id=session_id,
            chat_session_id=chat_session_id,
            user_id=user_id,
            provider_model=channel.model,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        return {
            "reply": reply,
            "channel": channel.public(),
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        }

    payload = {
        "model": channel.model,
        "messages": normalized,
        "temperature": temperature,
        "stream": False,
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)

    settings = get_settings()
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            response = client.post(
                _upstream_url(channel),
                json=payload,
                headers={"Authorization": f"Bearer {channel.api_key}", "Content-Type": "application/json"},
            )
    except httpx.HTTPError as exc:
        usage_service.record(
            session,
            prompt_tokens=sum(estimate_tokens(m["content"]) for m in normalized),
            completion_tokens=0,
            channel=channel.kind,
            agent_key=agent_key,
            session_id=session_id,
            chat_session_id=chat_session_id,
            user_id=user_id,
            provider_model=channel.model,
            latency_ms=int((time.monotonic() - started) * 1000),
            status="upstream_error",
        )
        _breaker_note(session, channel, False, f"不可达：{exc.__class__.__name__}")
        raise UpstreamError(f"上游模型不可达：{exc.__class__.__name__}") from exc

    if response.status_code >= 400:
        usage_service.record(
            session,
            prompt_tokens=sum(estimate_tokens(m["content"]) for m in normalized),
            completion_tokens=0,
            channel=channel.kind,
            agent_key=agent_key,
            session_id=session_id,
            chat_session_id=chat_session_id,
            user_id=user_id,
            provider_model=channel.model,
            status=f"http_{response.status_code}",
        )
        retry_after = (response.headers.get("retry-after") or "").strip()
        if response.status_code == 429:
            # 把上游的 Retry-After 原样透出：平台不做自动重试（会把限流放大成雪崩），
            # 由调用方按提示退避。
            detail = "上游限流（429）" + (
                f"，建议 {retry_after} 秒后重试" if retry_after else "，未返回 Retry-After"
            )
        else:
            detail = f"上游返回 {response.status_code}"
        _breaker_note(session, channel, False, detail)
        raise UpstreamError(detail)

    body = response.json()
    choices = body.get("choices") or []
    reply = ""
    if choices:
        message = choices[0].get("message") or {}
        reply = str(message.get("content") or "")
    usage = body.get("usage") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or sum(estimate_tokens(m["content"]) for m in normalized))
    completion_tokens = int(usage.get("completion_tokens") or estimate_tokens(reply))
    usage_service.record(
        session,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        channel=channel.kind,
        agent_key=agent_key,
        session_id=session_id,
        chat_session_id=chat_session_id,
        user_id=user_id,
        provider_model=channel.model,
        latency_ms=int((time.monotonic() - started) * 1000),
    )
    _breaker_note(session, channel, True)
    return {
        "reply": reply,
        "channel": channel.public(),
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


def stream_events(
    session: Session,
    messages: Iterable[dict],
    *,
    agent_key: str = "default",
    session_id: str | None = None,
    chat_session_id: str | None = None,
    user_id: str | None = None,
    temperature: float = 0.2,
) -> Iterator[str]:
    """NDJSON 事件流：delta → usage → done。供 agent-runtime 的 LlmAdapter 消费。"""

    preflight(session)
    channel = resolve_channel(session)
    normalized = _normalize_messages(messages)
    started = time.monotonic()

    blocked = _breaker_block(channel, session)
    if blocked:
        # 流式接口不能抛异常给调用方（连接会直接断），用一条 error 事件把原因交出去
        yield json.dumps({"type": "error", "message": blocked}, ensure_ascii=False) + "\n"
        return

    yield json.dumps({"type": "start", "channel": channel.kind, "model": channel.model}) + "\n"

    if channel.kind == "stub":
        reply = stub_reply(normalized)
        for index in range(0, len(reply), 24):
            yield json.dumps({"type": "delta", "content": reply[index : index + 24]}, ensure_ascii=False) + "\n"
        prompt_tokens = sum(estimate_tokens(m["content"]) for m in normalized)
        completion_tokens = estimate_tokens(reply)
        usage_service.record(
            session,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            channel="stub",
            agent_key=agent_key,
            session_id=session_id,
            chat_session_id=chat_session_id,
            user_id=user_id,
            provider_model=channel.model,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        yield json.dumps({"type": "usage", "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}) + "\n"
        yield json.dumps({"type": "done", "stub": True}) + "\n"
        return

    settings = get_settings()
    payload = {
        "model": channel.model,
        "messages": normalized,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    collected: list[str] = []
    prompt_tokens = 0
    completion_tokens = 0
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            with client.stream(
                "POST",
                _upstream_url(channel),
                json=payload,
                headers={"Authorization": f"Bearer {channel.api_key}", "Content-Type": "application/json"},
            ) as response:
                if response.status_code >= 400:
                    retry_after = (response.headers.get("retry-after") or "").strip()
                    detail = (
                        "上游限流（429）" + (f"，建议 {retry_after} 秒后重试" if retry_after else "")
                        if response.status_code == 429
                        else f"上游返回 {response.status_code}"
                    )
                    _breaker_note(session, channel, False, detail)
                    raise UpstreamError(detail)
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("usage"):
                        prompt_tokens = int(chunk["usage"].get("prompt_tokens") or 0)
                        completion_tokens = int(chunk["usage"].get("completion_tokens") or 0)
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            collected.append(piece)
                            yield json.dumps({"type": "delta", "content": piece}, ensure_ascii=False) + "\n"
    except httpx.HTTPError as exc:
        usage_service.record(
            session,
            prompt_tokens=sum(estimate_tokens(m["content"]) for m in normalized),
            completion_tokens=0,
            channel=channel.kind,
            agent_key=agent_key,
            session_id=session_id,
            chat_session_id=chat_session_id,
            user_id=user_id,
            provider_model=channel.model,
            status="upstream_error",
        )
        _breaker_note(session, channel, False, f"不可达：{exc.__class__.__name__}")
        yield json.dumps({"type": "error", "message": f"上游不可达：{exc.__class__.__name__}"}) + "\n"
        return

    reply = "".join(collected)
    prompt_tokens = prompt_tokens or sum(estimate_tokens(m["content"]) for m in normalized)
    completion_tokens = completion_tokens or estimate_tokens(reply)
    usage_service.record(
        session,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        channel=channel.kind,
        agent_key=agent_key,
        session_id=session_id,
        chat_session_id=chat_session_id,
        user_id=user_id,
        provider_model=channel.model,
        latency_ms=int((time.monotonic() - started) * 1000),
    )
    yield json.dumps({"type": "usage", "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}) + "\n"
    _breaker_note(session, channel, True)
    yield json.dumps({"type": "done", "stub": False}) + "\n"


def direct_complete(messages: Iterable[dict], *, temperature: float = 0.2) -> dict:
    """诊断用直连通道：不经过 DSH，也不写计量、不做配额判定。

    结果只用于对照排查，界面上必须标注「非 Agent 内核路径」。
    """

    settings = get_settings()
    if not settings.llm_configured:
        raise UpstreamError("未配置上游模型，直连通道不可用")
    normalized = _normalize_messages(messages)
    payload = {"model": settings.llm_model, "messages": normalized, "temperature": temperature, "stream": False}
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            response = client.post(
                f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise UpstreamError(f"直连通道不可达：{exc.__class__.__name__}") from exc
    if response.status_code >= 400:
        raise UpstreamError(f"直连通道返回 {response.status_code}")
    body = response.json()
    choices = body.get("choices") or []
    reply = str((choices[0].get("message") or {}).get("content") or "") if choices else ""
    return {
        "reply": reply,
        "channel": {"kind": "direct", "model": settings.llm_model, "note": "直连通道，非 Agent 内核路径"},
        "usage": body.get("usage") or {},
    }


def probe(session: Session) -> dict:
    """探活：按当前租户解析到的渠道做一次最小调用。"""

    channel = resolve_channel(session)
    # 推理型模型（如 deepseek-v4-1-flash）会先消耗 reasoning token：预算给太小，
    # content 会是空串，诊断里就看不出模型到底回了什么。96 足够覆盖思考 + 一句回答。
    result = complete(
        session,
        [{"role": "user", "content": "只回答两个字：正常"}],
        agent_key="diagnostics",
        max_tokens=96,
    )
    if channel.kind == "stub":
        return {
            "ok": True,
            "channel": result["channel"],
            "mode": "stub",
            "sample": result["reply"][:200],
            "usage": result["usage"],
            "detail": "桩通道跑通网关全链路；真实模型未配置，未发出任何上游请求",
        }
    return {
        "ok": True,
        "channel": result["channel"],
        "mode": "live",
        "sample": result["reply"][:200],
        "usage": result["usage"],
    }
