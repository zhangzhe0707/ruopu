"""模型治理能力域路由（FR-MDL-001..010）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.core.tenant_context import require_role
from app.services import governance

router = APIRouter()


class ModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str
    provider: str = ""
    label: str = ""
    context_window: int = 0
    modalities: list[str] = Field(default_factory=lambda: ["text"])
    status: str = "active"
    note: str = ""


class CredentialIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    env_var: str
    note: str = ""


class CapabilityIn(BaseModel):
    capability: str
    supported: bool = True
    note: str = ""


class RouteIn(BaseModel):
    capability: str = "default"
    chain: list[str] = Field(default_factory=list)
    enabled: bool = True


class RateLimitIn(BaseModel):
    scope: str = "tenant"
    scope_key: str = ""
    rpm: int = 60
    daily_tokens: int = 0
    concurrent: int = 2
    enabled: bool = True


class TemplateIn(BaseModel):
    key: str
    content: str
    variables: list[str] = Field(default_factory=list)


class SafetyRuleIn(BaseModel):
    key: str
    pattern: str
    action: str = "mask"
    category: str = "pii"
    enabled: bool = True


class SafetyCheckIn(BaseModel):
    text: str
    target: str = ""


class EvalIn(BaseModel):
    prompt: str
    model_ids: list[str] = Field(default_factory=list)


@router.get("/admin/models")
def list_models(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_models(session)


@router.put("/admin/models")
def upsert_model(
    payload: ModelIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.upsert_model(session, payload.model_dump())
    session.commit()
    return row


@router.get("/admin/model-credentials")
def list_credentials(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_credentials(session)


@router.post("/admin/model-credentials", status_code=201)
def rotate_credential(
    payload: CredentialIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.rotate_credential(session, payload.model_dump())
    session.commit()
    return row


@router.get("/admin/models/{model_id}/capabilities")
def list_capabilities(
    model_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_capabilities(session, model_id)


@router.put("/admin/models/{model_id}/capabilities")
def upsert_capability(
    model_id: str,
    payload: CapabilityIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.upsert_capability(session, model_id, payload.model_dump())
    session.commit()
    return row


@router.get("/admin/model-routes")
def list_routes(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_routes(session)


@router.put("/admin/model-routes")
def upsert_route(
    payload: RouteIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.upsert_route(session, payload.model_dump())
    session.commit()
    return row


@router.get("/diagnostics/model/breakers")
def list_breakers(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return governance.list_breakers(session)


@router.post("/diagnostics/model/breakers/{model_id}/reset")
def reset_breaker(
    model_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.reset_breaker(session, model_id)
    session.commit()
    return row


@router.post("/diagnostics/model/breakers/{model_id}/fail")
def breaker_failure(
    model_id: str,
    payload: dict | None = None,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    # 诊断写接口：member 若能写熔断，就能把本租户任意模型打成 open，让对话与评测
    # 一起降级。record_failure 本身不加角色校验——真实上游失败时是由普通成员的
    # 对话链路触发的，那一步必须能记失败；权限边界只能收在 HTTP 入口上。
    require_role(session, "admin")
    row = governance.record_failure(session, model_id, str((payload or {}).get("error") or ""))
    session.commit()
    return row


@router.get("/admin/rate-limits")
def list_rate_limits(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_rate_limits(session)


@router.put("/admin/rate-limits")
def upsert_rate_limit(
    payload: RateLimitIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.upsert_rate_limit(session, payload.model_dump())
    session.commit()
    return row


@router.post("/chat/sessions/{chat_id}/regenerate")
def regenerate(
    chat_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.regenerate(session, chat_id)
    session.commit()
    return row


@router.get("/chat/sessions/{chat_id}/generation-events")
def list_generation_events(
    chat_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_generation_events(session, chat_id)


@router.get("/admin/prompt-templates")
def list_templates(
    key: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_templates(session, key)


@router.put("/admin/prompt-templates")
def upsert_template(
    payload: TemplateIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.upsert_template(session, payload.model_dump())
    session.commit()
    return row


@router.get("/admin/safety-rules")
def list_safety_rules(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_safety_rules(session)


@router.put("/admin/safety-rules")
def upsert_safety_rule(
    payload: SafetyRuleIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.upsert_safety_rule(session, payload.model_dump())
    session.commit()
    return row


@router.post("/admin/safety-rules/check")
def check_safety(
    payload: SafetyCheckIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.check_safety(session, payload.text, target=payload.target)
    session.commit()
    return row


@router.get("/admin/model-evals")
def list_evals(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return governance.list_evals(session)


@router.post("/admin/model-evals", status_code=201)
def run_eval(
    payload: EvalIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = governance.run_eval(session, prompt=payload.prompt, model_ids=payload.model_ids)
    session.commit()
    return row
