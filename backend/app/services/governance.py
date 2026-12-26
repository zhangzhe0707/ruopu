"""模型治理服务（FR-MDL-001..010）。

边界：
- 凭据只存环境变量名；轮换不接收、不保存、不回显明文密钥。
- 熔断是进程内状态 + 数据库记录：连续失败达到阈值置 open，冷却后半开。
- 评测与降级都走既有 model_gateway；没有真实模型时得到的是桩回复，
  结论里必须标注这一点，不把桩结果当作真实模型能力。
- 安全规则只做确定性的正则匹配（脱敏/拦截），不做语义审核。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.conversation import ChatMessage, ChatSession
from app.models.governance import (
    GenerationEvent,
    ModelBreaker,
    ModelCapability,
    ModelCatalog,
    ModelCredential,
    ModelEvalRun,
    ModelRoute,
    PromptTemplate,
    RateLimit,
    SafetyEvent,
    SafetyRule,
)
from app.services import agent_client, audit, model_gateway

CAPABILITIES = {"tools", "vision", "json", "streaming", "long_context"}
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{1,119}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
FORBIDDEN_FIELDS = {"secret", "api_key", "apikey", "key", "token", "password"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=None) if value.tzinfo else value


def _load(text: str | None, default):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return default


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _reject_plaintext(payload: dict) -> None:
    for field in payload:
        if str(field).lower() in FORBIDDEN_FIELDS:
            raise ValidationError("本接口不接收明文密钥，请填写密钥所在的环境变量名")


# ---------------------------------------------------------------- 001 目录

def model_row(row: ModelCatalog) -> dict:
    return {
        "model_id": row.model_id,
        "provider": row.provider,
        "label": row.label,
        "context_window": row.context_window,
        "modalities": _load(row.modalities, []),
        "status": row.status,
        "note": row.note,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def upsert_model(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    _reject_plaintext(payload)
    context = require(session)
    model_id = str(payload.get("model_id") or "").strip()
    if not MODEL_ID_RE.match(model_id):
        raise ValidationError("模型标识格式不正确")
    status = str(payload.get("status") or "active")
    if status not in {"active", "disabled"}:
        raise ValidationError("状态只能是 active 或 disabled")
    row = session.scalars(
        select(ModelCatalog).where(
            ModelCatalog.tenant_id == context.tenant_id, ModelCatalog.model_id == model_id
        )
    ).first()
    if row is None:
        row = ModelCatalog(id=new_id("mdl"), tenant_id=context.tenant_id, model_id=model_id)
        session.add(row)
    row.provider = str(payload.get("provider") or "")[:64]
    row.label = str(payload.get("label") or model_id)[:120]
    row.context_window = int(payload.get("context_window") or 0)
    row.modalities = _dump(payload.get("modalities") or ["text"])
    row.status = status
    row.note = str(payload.get("note") or "")[:300]
    row.updated_by = context.user_id or ""
    session.flush()
    audit.log(session, action="model.catalog.update", target=model_id,
              detail={"status": status, "context_window": row.context_window})
    return model_row(row)


def list_models(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(ModelCatalog).where(ModelCatalog.tenant_id == context.tenant_id)
        .order_by(ModelCatalog.model_id)
    )
    return [model_row(row) for row in rows]


def _model(session: Session, model_id: str) -> ModelCatalog:
    context = require(session)
    row = session.scalars(
        select(ModelCatalog).where(
            ModelCatalog.tenant_id == context.tenant_id, ModelCatalog.model_id == model_id
        )
    ).first()
    if not row:
        raise NotFound("模型不存在")
    return row


# ---------------------------------------------------------------- 002 凭据

def credential_row(row: ModelCredential) -> dict:
    present = bool(os.environ.get(row.env_var, "").strip())
    return {
        "provider": row.provider,
        "env_var": row.env_var,
        "present": present,
        "last_rotated_at": row.last_rotated_at.isoformat() if row.last_rotated_at else None,
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "note": row.note,
    }


def list_credentials(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(ModelCredential).where(ModelCredential.tenant_id == context.tenant_id)
        .order_by(ModelCredential.provider)
    )
    return [credential_row(row) for row in rows]


def rotate_credential(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    _reject_plaintext(payload)
    context = require(session)
    provider = str(payload.get("provider") or "").strip()
    env_var = str(payload.get("env_var") or "").strip()
    if not provider:
        raise ValidationError("请填写提供方")
    if not ENV_RE.match(env_var):
        raise ValidationError("环境变量名只能是字母、数字与下划线，且不以数字开头")
    row = session.scalars(
        select(ModelCredential).where(
            ModelCredential.tenant_id == context.tenant_id, ModelCredential.provider == provider
        )
    ).first()
    if row is None:
        row = ModelCredential(id=new_id("mcr"), tenant_id=context.tenant_id, provider=provider)
        session.add(row)
    row.env_var = env_var
    row.present = bool(os.environ.get(env_var, "").strip())
    row.last_rotated_at = _now()
    row.last_checked_at = _now()
    row.note = str(payload.get("note") or "")[:300]
    session.flush()
    audit.log(session, action="model.credential.rotate", target=provider,
              detail={"env_var": env_var, "present": row.present})
    return credential_row(row)


# ---------------------------------------------------------------- 003 能力

def list_capabilities(session: Session, model_id: str) -> list[dict]:
    require_role(session, "member")
    _model(session, model_id)
    context = require(session)
    rows = session.scalars(
        select(ModelCapability).where(
            ModelCapability.tenant_id == context.tenant_id,
            ModelCapability.model_id == model_id,
        )
    )
    return [
        {"capability": row.capability, "supported": row.supported, "note": row.note}
        for row in rows
    ]


def upsert_capability(session: Session, model_id: str, payload: dict) -> dict:
    require_role(session, "admin")
    _model(session, model_id)
    context = require(session)
    capability = str(payload.get("capability") or "").strip()
    if capability not in CAPABILITIES:
        raise ValidationError(f"能力只能是 {'/'.join(sorted(CAPABILITIES))}")
    row = session.scalars(
        select(ModelCapability).where(
            ModelCapability.tenant_id == context.tenant_id,
            ModelCapability.model_id == model_id,
            ModelCapability.capability == capability,
        )
    ).first()
    if row is None:
        row = ModelCapability(
            id=new_id("mcap"), tenant_id=context.tenant_id, model_id=model_id, capability=capability
        )
        session.add(row)
    row.supported = bool(payload.get("supported"))
    row.note = str(payload.get("note") or "")[:200]
    session.flush()
    audit.log(session, action="model.capability.update", target=model_id,
              detail={"capability": capability, "supported": row.supported})
    return {"model_id": model_id, "capability": capability, "supported": row.supported}


# ---------------------------------------------------------------- 004 路由

def route_row(row: ModelRoute) -> dict:
    return {
        "capability": row.capability,
        "chain": _load(row.chain, []),
        "enabled": row.enabled,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_routes(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(ModelRoute).where(ModelRoute.tenant_id == context.tenant_id)
        .order_by(ModelRoute.capability)
    )
    return [route_row(row) for row in rows]


def upsert_route(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    capability = str(payload.get("capability") or "default").strip()
    chain = [str(item) for item in payload.get("chain") or []]
    if not chain:
        raise ValidationError("回退链至少需要一个模型")
    for model_id in chain:
        _model(session, model_id)
    row = session.scalars(
        select(ModelRoute).where(
            ModelRoute.tenant_id == context.tenant_id, ModelRoute.capability == capability
        )
    ).first()
    if row is None:
        row = ModelRoute(id=new_id("mrt"), tenant_id=context.tenant_id, capability=capability)
        session.add(row)
    row.chain = _dump(chain)
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    audit.log(session, action="model.route.update", target=capability,
              detail={"chain": chain, "enabled": row.enabled})
    return route_row(row)


def _breaker(session: Session, model_id: str) -> ModelBreaker | None:
    context = require(session)
    return session.scalars(
        select(ModelBreaker).where(
            ModelBreaker.tenant_id == context.tenant_id, ModelBreaker.model_id == model_id
        )
    ).first()


def breaker_state(session: Session, model_id: str) -> str:
    row = _breaker(session, model_id)
    if not row:
        return "closed"
    if row.state == "open":
        opened = _naive(row.opened_at)
        if opened and _naive(_now()) - opened > timedelta(seconds=row.cooldown_seconds):
            row.state = "half_open"
            session.flush()
            return "half_open"
    return row.state


def effective_chain(session: Session, capability: str = "default") -> list[str]:
    context = require(session)
    row = session.scalars(
        select(ModelRoute).where(
            ModelRoute.tenant_id == context.tenant_id, ModelRoute.capability == capability
        )
    ).first()
    if not row or not row.enabled:
        return []
    chain = _load(row.chain, [])
    return [model_id for model_id in chain if breaker_state(session, model_id) != "open"]


def list_breakers(session: Session) -> dict:
    require_role(session, "member")
    context = require(session)
    rows = list(
        session.scalars(
            select(ModelBreaker).where(ModelBreaker.tenant_id == context.tenant_id)
            .order_by(ModelBreaker.model_id)
        )
    )
    return {
        "breakers": [
            {
                "model_id": row.model_id,
                "state": breaker_state(session, row.model_id),
                "failures": row.failures,
                "threshold": row.threshold,
                "cooldown_seconds": row.cooldown_seconds,
                "opened_at": row.opened_at.isoformat() if row.opened_at else None,
                "last_error": row.last_error,
            }
            for row in rows
        ],
        "routes": [
            {"capability": item.capability, "effective_chain": effective_chain(session, item.capability)}
            for item in session.scalars(
                select(ModelRoute).where(
                    ModelRoute.tenant_id == context.tenant_id, ModelRoute.enabled.is_(True)
                )
            )
        ],
    }


def record_failure(session: Session, model_id: str, error: str = "") -> dict:
    context = require(session)
    row = _breaker(session, model_id)
    if row is None:
        row = ModelBreaker(
            id=new_id("mbr"),
            tenant_id=context.tenant_id,
            model_id=model_id,
            state="closed",
            failures=0,
            threshold=3,
            cooldown_seconds=60,
            last_error="",
        )
        session.add(row)
    row.failures += 1
    row.last_error = str(error or "")[:300]
    if row.failures >= row.threshold and row.state != "open":
        row.state = "open"
        row.opened_at = _now()
        audit.log(session, action="model.breaker.trip", target=model_id,
                  status="open", detail={"failures": row.failures, "error": row.last_error})
    session.flush()
    return {"model_id": model_id, "state": row.state, "failures": row.failures}


def record_success(session: Session, model_id: str) -> dict:
    """一次成功就把连续失败清零，并让半开/打开回到闭合。

    没有这一步，熔断只能靠手工重置：真实上游恢复之后，平台还会一直拒绝对它发请求。
    """

    context = require(session)
    row = _breaker(session, model_id)
    if row is None:
        return {"model_id": model_id, "state": "closed", "failures": 0}
    if row.failures or row.state != "closed":
        row.failures = 0
        row.state = "closed"
        row.opened_at = None
        row.last_error = ""
        session.flush()
    return {"model_id": model_id, "state": row.state, "failures": row.failures}


def reset_breaker(session: Session, model_id: str) -> dict:
    require_role(session, "admin")
    row = _breaker(session, model_id)
    if row is None:
        raise NotFound("没有该模型的熔断记录")
    row.state = "closed"
    row.failures = 0
    row.opened_at = None
    session.flush()
    audit.log(session, action="model.breaker.reset", target=model_id)
    return {"model_id": model_id, "state": row.state, "failures": row.failures}


# ---------------------------------------------------------------- 006 限流

def rate_row(row: RateLimit) -> dict:
    return {
        "scope": row.scope,
        "scope_key": row.scope_key,
        "rpm": row.rpm,
        "daily_tokens": row.daily_tokens,
        "concurrent": row.concurrent,
        "enabled": row.enabled,
    }


def list_rate_limits(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(RateLimit).where(RateLimit.tenant_id == context.tenant_id)
        .order_by(RateLimit.scope, RateLimit.scope_key)
    )
    return [rate_row(row) for row in rows]


def upsert_rate_limit(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    scope = str(payload.get("scope") or "tenant")
    if scope not in {"tenant", "model"}:
        raise ValidationError("限流范围只能是 tenant 或 model")
    rpm = int(payload["rpm"]) if payload.get("rpm") is not None else 60
    daily = int(payload["daily_tokens"]) if payload.get("daily_tokens") is not None else 0
    concurrent = int(payload["concurrent"]) if payload.get("concurrent") is not None else 2
    if rpm < 1:
        raise ValidationError("每分钟请求数至少为 1")
    if daily < 0:
        raise ValidationError("每日 token 上限不能为负")
    if concurrent < 1:
        raise ValidationError("并发上限至少为 1")
    scope_key = str(payload.get("scope_key") or ("" if scope == "tenant" else "")).strip()
    if scope == "model":
        _model(session, scope_key)
    row = session.scalars(
        select(RateLimit).where(
            RateLimit.tenant_id == context.tenant_id,
            RateLimit.scope == scope,
            RateLimit.scope_key == scope_key,
        )
    ).first()
    if row is None:
        row = RateLimit(
            id=new_id("rlim"), tenant_id=context.tenant_id, scope=scope, scope_key=scope_key
        )
        session.add(row)
    row.rpm = rpm
    row.daily_tokens = daily
    row.concurrent = concurrent
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    audit.log(session, action="model.ratelimit.update", target=f"{scope}:{scope_key}",
              detail={"rpm": rpm, "daily_tokens": daily, "concurrent": concurrent})
    return rate_row(row)


# ---------------------------------------------------------------- 007 再生成

def record_event(session: Session, chat_id: str, *, kind: str, status: str = "",
                 turn_id: str = "", payload: str = "") -> GenerationEvent:
    context = require(session)
    seq = session.scalars(
        select(GenerationEvent.seq)
        .where(GenerationEvent.tenant_id == context.tenant_id, GenerationEvent.chat_id == chat_id)
        .order_by(GenerationEvent.seq.desc())
    ).first() or 0
    row = GenerationEvent(
        id=new_id("gev"),
        tenant_id=context.tenant_id,
        chat_id=chat_id,
        turn_id=turn_id,
        seq=seq + 1,
        kind=kind,
        status=status,
        payload=payload[:4000],
    )
    session.add(row)
    session.flush()
    return row


def list_generation_events(session: Session, chat_id: str) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(GenerationEvent)
        .where(GenerationEvent.tenant_id == context.tenant_id, GenerationEvent.chat_id == chat_id)
        .order_by(GenerationEvent.seq)
    )
    return [
        {"seq": row.seq, "kind": row.kind, "status": row.status,
         "turn_id": row.turn_id, "payload": row.payload,
         "at": row.created_at.isoformat()}
        for row in rows
    ]


def regenerate(session: Session, chat_id: str) -> dict:
    """按最后一条用户消息重新生成一版回答；保留原回答，不删除历史。"""
    require_role(session, "member")
    context = require(session)
    chat = session.get(ChatSession, chat_id)
    if not chat or chat.tenant_id != context.tenant_id:
        raise NotFound("会话不存在")
    messages = list(
        session.scalars(
            select(ChatMessage).where(ChatMessage.session_id == chat_id).order_by(ChatMessage.seq)
        )
    )
    last_user = ""
    last_assistant_index = -1
    for index, message in enumerate(messages):
        if message.role == "user":
            last_user = message.content
        elif message.role == "assistant":
            last_assistant_index = index
    if not last_user:
        raise Conflict("没有可重新生成的用户消息")
    next_seq = (messages[-1].seq if messages else 0) + 1
    record_event(session, chat_id, kind="start", status="running",
                 payload="regenerate")
    try:
        result = agent_client.run_turn(session, last_user, agent_key=chat.agent_key, title=chat.title)
        row = ChatMessage(
            id=new_id("msg"),
            tenant_id=context.tenant_id,
            session_id=chat_id,
            seq=next_seq,
            role="assistant",
            content=result.reply,
            channel="regenerate",
            transport=result.executor,
            citations="[]",
            status="complete",
        )
        session.add(row)
        record_event(session, chat_id, kind="done", status="ok",
                     turn_id=result.session_id or "", payload=result.reply[:200])
    except Exception as exc:  # noqa: BLE001
        record_event(session, chat_id, kind="done", status="failed", payload=str(exc)[:200])
        raise
    session.flush()
    audit.log(session, action="chat.turn.regenerate", target=chat_id,
              detail={"seq": next_seq, "replaced_seq": messages[last_assistant_index].seq
                      if last_assistant_index >= 0 else None})
    return {
        "chat_id": chat_id,
        "seq": next_seq,
        "content": row.content,
        "original_seq": messages[last_assistant_index].seq if last_assistant_index >= 0 else None,
    }


# ---------------------------------------------------------------- 008 提示模板

def list_templates(session: Session, key: str = "") -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(PromptTemplate).where(PromptTemplate.tenant_id == context.tenant_id)
    if key:
        stmt = stmt.where(PromptTemplate.key == key)
    rows = session.scalars(stmt.order_by(PromptTemplate.key, PromptTemplate.version.desc()))
    return [
        {"key": row.key, "version": row.version, "content": row.content,
         "variables": _load(row.variables, []), "status": row.status,
         "created_at": row.created_at.isoformat()}
        for row in rows
    ]


def upsert_template(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    key = str(payload.get("key") or "").strip()
    content = str(payload.get("content") or "")
    if not key:
        raise ValidationError("请填写模板标识")
    if not content.strip():
        raise ValidationError("模板内容不能为空")
    variables = [str(item) for item in payload.get("variables") or []]
    last = session.scalars(
        select(PromptTemplate)
        .where(PromptTemplate.tenant_id == context.tenant_id, PromptTemplate.key == key)
        .order_by(PromptTemplate.version.desc())
    ).first()
    version = (last.version + 1) if last else 1
    if last:
        last.status = "archived"
    row = PromptTemplate(
        id=new_id("ptpl"),
        tenant_id=context.tenant_id,
        key=key,
        version=version,
        content=content,
        variables=_dump(variables),
        status="active",
        created_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="prompt.template.update", target=key,
              detail={"version": version, "variables": variables})
    return {"key": key, "version": version, "content": content,
            "variables": variables, "status": "active"}


# ---------------------------------------------------------------- 009 安全规则

def list_safety_rules(session: Session) -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    rows = session.scalars(
        select(SafetyRule).where(SafetyRule.tenant_id == context.tenant_id).order_by(SafetyRule.key)
    )
    return [
        {"key": row.key, "pattern": row.pattern, "action": row.action,
         "category": row.category, "enabled": row.enabled}
        for row in rows
    ]


def upsert_safety_rule(session: Session, payload: dict) -> dict:
    require_role(session, "admin")
    context = require(session)
    key = str(payload.get("key") or "").strip()
    pattern = str(payload.get("pattern") or "")
    action = str(payload.get("action") or "mask")
    if not key:
        raise ValidationError("请填写规则标识")
    if not pattern:
        raise ValidationError("规则需要正则表达式")
    if action not in {"mask", "block"}:
        raise ValidationError("动作只能是 mask 或 block")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValidationError(f"正则表达式无效：{exc}") from None
    row = session.scalars(
        select(SafetyRule).where(
            SafetyRule.tenant_id == context.tenant_id, SafetyRule.key == key
        )
    ).first()
    if row is None:
        row = SafetyRule(id=new_id("srul"), tenant_id=context.tenant_id, key=key)
        session.add(row)
    row.pattern = pattern[:300]
    row.action = action
    row.category = str(payload.get("category") or "pii")[:32]
    row.enabled = bool(payload.get("enabled", True))
    session.flush()
    audit.log(session, action="safety.rule.update", target=key,
              detail={"action": action, "category": row.category})
    return {"key": key, "pattern": row.pattern, "action": action,
            "category": row.category, "enabled": row.enabled}


def check_safety(session: Session, text: str, *, target: str = "") -> dict:
    require_role(session, "member")
    context = require(session)
    rules = list(
        session.scalars(
            select(SafetyRule).where(
                SafetyRule.tenant_id == context.tenant_id, SafetyRule.enabled.is_(True)
            )
        )
    )
    masked = str(text or "")
    blocked = False
    hits: list[str] = []
    for rule in rules:
        regex = re.compile(rule.pattern)
        if not regex.search(masked):
            continue
        hits.append(rule.key)
        snippet = regex.search(masked).group(0)[:120]  # type: ignore[union-attr]
        session.add(
            SafetyEvent(
                id=new_id("sevt"),
                tenant_id=context.tenant_id,
                rule_key=rule.key,
                action=rule.action,
                snippet=snippet,
                target=str(target or "")[:80],
            )
        )
        if rule.action == "block":
            blocked = True
        else:
            masked = regex.sub("***", masked)
    session.flush()
    return {"blocked": blocked, "hits": hits, "text": masked}


# ---------------------------------------------------------------- 010 评测

def run_eval(session: Session, *, prompt: str, model_ids: list[str]) -> dict:
    require_role(session, "member")
    context = require(session)
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValidationError("请填写评测题目")
    if not model_ids:
        raise ValidationError("至少选择一个模型")
    for model_id in model_ids:
        _model(session, model_id)
    results = []
    scores: dict[str, float] = {}
    channel = ""
    for model_id in model_ids:
        entry = {"model_id": model_id}
        try:
            response = model_gateway.complete(
                session,
                [{"role": "user", "content": prompt}],
                agent_key=f"eval-{model_id}",
                max_tokens=256,
            )
            reply = str(response.get("reply") or "")
            channel = str(response.get("channel") or channel)
            entry["reply"] = reply
            entry["ok"] = bool(reply.strip())
            # 确定性打分：是否非空 + 是否覆盖题目中的关键词 + 长度是否合理
            tokens = [token for token in re.split(r"\s+", prompt) if len(token) > 1]
            covered = sum(1 for token in tokens if token in reply)
            length_score = min(1.0, len(reply) / 200)
            score = round(min(1.0, 0.5 * (covered / max(1, len(tokens))) + 0.5 * length_score), 3)
            scores[model_id] = score
        except Exception as exc:  # noqa: BLE001
            entry["ok"] = False
            entry["error"] = str(exc)[:300]
            scores[model_id] = 0.0
        results.append(entry)
    row = ModelEvalRun(
        id=new_id("mev"),
        tenant_id=context.tenant_id,
        prompt=prompt,
        model_ids=_dump(model_ids),
        results=_dump(results),
        scores=_dump(scores),
        status="completed",
        created_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    audit.log(session, action="model.eval.run", target=row.id,
              detail={"models": model_ids, "channel": channel})
    return {
        "id": row.id,
        "prompt": prompt,
        "models": model_ids,
        "results": results,
        "scores": scores,
        "channel": channel,
        "note": "结论基于当前解析到的通道；channel=stub 时是桩回复，不代表真实模型能力",
    }


def list_evals(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(ModelEvalRun).where(ModelEvalRun.tenant_id == context.tenant_id)
        .order_by(ModelEvalRun.created_at.desc())
    )
    return [
        {"id": row.id, "prompt": row.prompt, "models": _load(row.model_ids, []),
         "scores": _load(row.scores, {}), "status": row.status,
         "created_at": row.created_at.isoformat()}
        for row in rows
    ]
