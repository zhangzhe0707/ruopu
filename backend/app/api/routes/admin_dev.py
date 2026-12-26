"""租户管理与开发者能力域路由（FR-ADM-001..008 / FR-DEV-002..007）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session, optional_principal
from app.services import admin_dev

router = APIRouter()


class LifecycleIn(BaseModel):
    event: str
    note: str = ""


class DepartmentIn(BaseModel):
    name: str
    parent_id: str = ""


class AttributesIn(BaseModel):
    department: str = ""
    job_level: str = ""
    data_level: str = "internal"
    title: str = ""


class RoleIn(BaseModel):
    key: str
    name: str = ""
    permissions: list[str] = Field(default_factory=list)


class IdpIn(BaseModel):
    provider: str
    issuer: str = ""
    client_id: str = ""
    secret_env: str = ""
    mode: str = "local_oidc"
    mfa_required: bool = False
    enabled: bool = True


class SsoIn(BaseModel):
    """SSO 登录。

    local_oidc 模式用 email + exp + assertion（HMAC）；oidc 模式只用 assertion（ID Token），
    email 留空时取自已验签的令牌声明——所以这两项给默认值，不强制调用方填。
    """

    provider: str
    email: str = ""
    exp: int = 0
    assertion: str
    # 未登录调用时用来定位身份源所属租户（id 或 slug）；已登录时忽略。
    tenant: str = ""


class MfaVerifyIn(BaseModel):
    challenge: str
    code: str


class MfaFactorIn(BaseModel):
    user_id: str
    secret_env: str
    confirmed: bool = False


class ConfigIn(BaseModel):
    key: str
    value: str
    scope: str = "feature"
    secret: bool = False


class ExportIn(BaseModel):
    data_type: str
    format: str = "json"


class VersionIn(BaseModel):
    component: str
    version: str
    note: str = ""


class SdkIn(BaseModel):
    name: str
    version: str
    checksum: str = ""
    url: str = ""
    notes: str = ""


class SchemaIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    # 字段名不能叫 schema：会遮蔽 BaseModel.schema 并触发 Pydantic 警告；
    # 对外 JSON 字段名仍保持 schema，旧客户端无需改动。
    schema_: dict = Field(default_factory=dict, alias="schema")


class SubscriptionIn(BaseModel):
    key: str
    events: list[str] = Field(default_factory=list)
    target_url: str
    secret_env: str = ""


class SandboxIn(BaseModel):
    language: str = "python"
    code: str


class AppIn(BaseModel):
    key: str
    name: str = ""
    description: str = ""


class AppReleaseIn(BaseModel):
    version: str
    notes: str = ""


class DeveloperIn(BaseModel):
    user_id: str
    name: str = ""
    rpm: int = 60
    daily_tokens: int = 200000


@router.get("/admin/tenant/lifecycle")
def list_lifecycle(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_lifecycle(session)


@router.post("/admin/tenant/lifecycle", status_code=201)
def record_lifecycle(
    payload: LifecycleIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.record_lifecycle(session, event=payload.event, note=payload.note)
    session.commit()
    return row


@router.get("/admin/departments")
def list_departments(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_departments(session)


@router.post("/admin/departments", status_code=201)
def create_department(
    payload: DepartmentIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.create_department(session, name=payload.name, parent_id=payload.parent_id)
    session.commit()
    return row


@router.get("/admin/departments/attributes")
def list_attributes(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_user_attributes(session)


@router.put("/admin/departments/users/{user_id}/attributes")
def set_attributes(
    user_id: str,
    payload: AttributesIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.set_user_attributes(
        session, user_id=user_id, department=payload.department,
        job_level=payload.job_level, data_level=payload.data_level, title=payload.title,
    )
    session.commit()
    return row


@router.get("/admin/roles")
def list_roles(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_roles(session)


@router.post("/admin/roles", status_code=201)
def upsert_role(
    payload: RoleIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.upsert_role(
        session, key=payload.key, name=payload.name, permissions=payload.permissions
    )
    session.commit()
    return row


@router.get("/admin/idps")
def list_idps(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_idps(session)


@router.post("/admin/idps", status_code=201)
def upsert_idp(
    payload: IdpIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.upsert_idp(session, payload.model_dump())
    session.commit()
    return row


@router.post("/admin/mfa-factors")
def set_mfa(
    payload: MfaFactorIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.set_mfa_factor(
        session, user_id=payload.user_id, secret_env=payload.secret_env,
        confirmed=payload.confirmed,
    )
    session.commit()
    return row


@router.post("/auth/sso")
def sso_login(
    payload: SsoIn,
    session: Session = Depends(db_session),
    principal: Principal | None = Depends(optional_principal),
) -> dict:
    row = admin_dev.sso_login(
        session, provider=payload.provider, email=payload.email,
        exp=payload.exp, assertion=payload.assertion, tenant_hint=payload.tenant,
    )
    session.commit()
    return row


@router.post("/auth/mfa")
def mfa_verify(
    payload: MfaVerifyIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.mfa_verify(session, challenge=payload.challenge, code=payload.code)
    session.commit()
    return row


@router.get("/admin/config")
def list_config(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_config(session)


@router.put("/admin/config")
def upsert_config(
    payload: ConfigIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.upsert_config(
        session, key=payload.key, value=payload.value,
        scope=payload.scope, secret=payload.secret,
    )
    session.commit()
    return row


@router.get("/admin/data-export")
def list_exports(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_exports(session)


@router.post("/admin/data-export", status_code=201)
def request_export(
    payload: ExportIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.request_export(session, data_type=payload.data_type, fmt=payload.format)
    session.commit()
    return row


@router.get("/admin/system")
def system_info(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return admin_dev.system_info(session)


@router.post("/admin/system/versions", status_code=201)
def record_version(
    payload: VersionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.record_version(
        session, component=payload.component, version=payload.version, note=payload.note
    )
    session.commit()
    return row


@router.get("/developer/sdk")
def list_sdk(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_sdk(session)


@router.post("/developer/sdk", status_code=201)
def publish_sdk(
    payload: SdkIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.publish_sdk(
        session, name=payload.name, version=payload.version,
        checksum=payload.checksum, url=payload.url, notes=payload.notes,
    )
    session.commit()
    return row


@router.get("/skills/schemas")
def list_schemas(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_tool_schemas(session)


@router.put("/skills/{key}/schema")
def upsert_schema(
    key: str,
    payload: SchemaIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.upsert_tool_schema(session, key, payload.schema_)
    session.commit()
    return row


@router.get("/developer/subscriptions")
def list_event_subscriptions(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_subscriptions(session)


@router.post("/developer/subscriptions", status_code=201)
def create_event_subscription(
    payload: SubscriptionIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.create_subscription(
        session, key=payload.key, events=payload.events,
        target_url=payload.target_url, secret_env=payload.secret_env,
    )
    session.commit()
    return row


@router.get("/developer/sandbox")
def list_sandbox(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_sandbox_runs(session)


@router.get("/developer/sandbox/status")
def sandbox_status(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """引擎是否可用、隔离参数是什么。界面据此显示「能真跑」还是「不可用及原因」。"""

    return admin_dev.sandbox_status(session)


@router.post("/developer/sandbox")
def run_sandbox(
    payload: SandboxIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.run_sandbox(session, language=payload.language, code=payload.code)
    session.commit()
    return row


@router.get("/developer/apps")
def list_apps(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_apps(session)


@router.post("/developer/apps", status_code=201)
def create_app(
    payload: AppIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.create_app(
        session, key=payload.key, name=payload.name, description=payload.description
    )
    session.commit()
    return row


@router.get("/developer/apps/{app_id}/releases")
def list_releases(
    app_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_app_releases(session, app_id)


@router.post("/developer/apps/{app_id}/releases", status_code=201)
def release_app(
    app_id: str,
    payload: AppReleaseIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.release_app(session, app_id, version=payload.version, notes=payload.notes)
    session.commit()
    return row


@router.get("/developer/accounts")
def list_developers(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return admin_dev.list_developers(session)


@router.post("/developer/accounts", status_code=201)
def upsert_developer(
    payload: DeveloperIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = admin_dev.upsert_developer(
        session, user_id=payload.user_id, name=payload.name,
        rpm=payload.rpm, daily_tokens=payload.daily_tokens,
    )
    session.commit()
    return row
