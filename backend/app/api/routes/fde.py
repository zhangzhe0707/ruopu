"""FDE 实施域路由。

两类调用方，两种凭据，互不复用：
  - 平台运营台：`require_platform_operator`（角色 + 运维租户双重校验）。
  - 目标机上的 CLI：`X-FDE-Token` 实施令牌，只在本项目范围内有效，可吊销。

写接口一律显式 commit；租户作用域由 deps/tenant_context 维护，路由不接受 tenant_id。
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterator

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, db_session, require_platform_operator
from app.core.errors import Forbidden, Unauthorized, ValidationError
from app.core.tenant_context import detach
from app.services import fde as fde_service
from app.services.fde import FdeTokenScope

router = APIRouter()


class _TokenDependency:
    """解析实施令牌：校验通过后把会话收敛到令牌所属租户，请求结束再解绑。"""

    def __call__(
        self,
        x_fde_token: str | None = Header(default=None, alias="X-FDE-Token"),
        session: Session = Depends(db_session),
    ) -> Iterator[FdeTokenScope]:
        if not x_fde_token:
            raise Unauthorized("缺少实施令牌（请求头 X-FDE-Token）")
        scope = fde_service.attach_token(session, x_fde_token)
        try:
            yield scope
        finally:
            detach(session)


fde_token = _TokenDependency()


class ProjectIn(BaseModel):
    code: str
    customer_name: str
    mode: str = "private"
    owner: str = ""
    target_host: str = ""
    host_profile: dict = Field(default_factory=dict)
    note: str = ""


class StageAdvanceIn(BaseModel):
    stage: str
    evidence_kind: str = ""
    evidence_ref: str = ""
    evidence_sha256: str = ""
    summary: str = ""
    note: str = ""


class StageRollbackIn(BaseModel):
    stage: str
    reason: str = ""


class ChecklistIn(BaseModel):
    status: str
    evidence_ref: str = ""
    note: str = ""


class TokenIn(BaseModel):
    name: str = ""
    scopes: str = "runs:write,evidence:write"
    expires_in_days: int | None = 30


class RunIn(BaseModel):
    kind: str
    mode: str = ""
    version_from: str = ""
    version_to: str = ""
    host_profile: dict = Field(default_factory=dict)
    summary: str = ""


class EventsIn(BaseModel):
    events: list[dict] = Field(default_factory=list)


class FinishIn(BaseModel):
    status: str
    exit_code: int | None = None
    summary: str = ""
    report_path: str = ""
    version_to: str = ""


class SnapshotIn(BaseModel):
    path: str
    manifest_sha256: str
    run_id: str | None = None
    size_bytes: int = 0
    kind: str = "pre_stage"
    note: str = ""


class EvidenceIn(BaseModel):
    kind: str
    filename: str = ""
    sha256: str
    content_base64: str = ""
    content_text: str = ""
    summary: str = ""
    payload: dict = Field(default_factory=dict)
    run_id: str | None = None


def _decode_evidence(payload: EvidenceIn) -> bytes:
    if payload.content_base64:
        try:
            return base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValidationError(f"content_base64 不是合法的 base64：{exc}") from exc
    return payload.content_text.encode("utf-8")


def _scoped_run(session: Session, scope: FdeTokenScope, run_id: str):
    run = fde_service.get_run(session, run_id)
    if run.project_id != scope.project.id:
        raise Forbidden("实施令牌只能操作所属项目的部署运行")
    return run


# --------------------------------------------------------------------------
# 运营台：项目台账
# --------------------------------------------------------------------------


@router.get("/fde/projects")
def list_projects(
    keyword: str = Query(default=""),
    stage: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    return fde_service.list_projects(
        session, keyword=keyword, stage=stage, page=page, page_size=page_size
    )


@router.post("/fde/projects")
def create_project(
    payload: ProjectIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.create_project(
        session,
        code=payload.code,
        customer_name=payload.customer_name,
        mode=payload.mode,
        owner=payload.owner,
        target_host=payload.target_host,
        host_profile=payload.host_profile,
        note=payload.note,
        actor_id=principal.user.id,
    )
    session.commit()
    return {"project": fde_service.project_row(project)}


@router.get("/fde/projects/{project_id}")
def project_detail(
    project_id: str,
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    return fde_service.project_detail(session, project)


@router.post("/fde/projects/{project_id}/stage/advance")
def advance_stage(
    project_id: str,
    payload: StageAdvanceIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    result = fde_service.advance_stage(
        session,
        project,
        target=payload.stage,
        evidence_kind=payload.evidence_kind,
        evidence_ref=payload.evidence_ref,
        evidence_sha256=payload.evidence_sha256,
        summary=payload.summary,
        note=payload.note,
        actor_id=principal.user.id,
    )
    session.commit()
    return result


@router.post("/fde/projects/{project_id}/stage/rollback")
def rollback_stage(
    project_id: str,
    payload: StageRollbackIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    result = fde_service.rollback_stage(
        session, project, target=payload.stage, reason=payload.reason, actor_id=principal.user.id
    )
    session.commit()
    return result


@router.post("/fde/projects/{project_id}/checklist/{item_key}")
def update_checklist(
    project_id: str,
    item_key: str,
    payload: ChecklistIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    row = fde_service.update_checklist_item(
        session,
        project,
        item_key,
        status=payload.status,
        evidence_ref=payload.evidence_ref,
        note=payload.note,
        actor_id=principal.user.id,
    )
    session.commit()
    return {"item": row}


@router.get("/fde/projects/{project_id}/runs")
def list_runs(
    project_id: str,
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    detail = fde_service.project_detail(session, project)
    return {"items": detail["runs"], "snapshots": detail["snapshots"]}


# --------------------------------------------------------------------------
# 运营台：令牌与证据
# --------------------------------------------------------------------------


@router.post("/fde/projects/{project_id}/tokens")
def issue_token(
    project_id: str,
    payload: TokenIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    row, plaintext = fde_service.issue_token(
        session,
        project,
        name=payload.name,
        scopes=payload.scopes,
        expires_in_days=payload.expires_in_days,
    )
    session.commit()
    return {
        "token": fde_service.token_row(row),
        "plaintext": plaintext,
        "first_command": (
            f"python3 tools/fde/fde.py plan --project {project.code} --token {plaintext}"
        ),
        "notice": "令牌明文只显示这一次；吊销后立即失效。",
    }


@router.post("/fde/projects/{project_id}/tokens/{token_id}/revoke")
def revoke_token(
    project_id: str,
    token_id: str,
    payload: dict | None = None,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    reason = str((payload or {}).get("reason") or "")
    row = fde_service.revoke_token(session, project, token_id, reason=reason)
    session.commit()
    return {"token": fde_service.token_row(row)}


@router.post("/fde/projects/{project_id}/evidence")
def import_evidence(
    project_id: str,
    payload: EvidenceIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(require_platform_operator),
) -> dict:
    project = fde_service.get_project(session, project_id)
    row = fde_service.import_evidence(
        session,
        project,
        kind=payload.kind,
        filename=payload.filename,
        sha256=payload.sha256,
        content=_decode_evidence(payload),
        summary=payload.summary,
        payload=payload.payload,
        run_id=payload.run_id,
        source="operator",
    )
    session.commit()
    return {"evidence": fde_service.evidence_row(row), "accepted": True}


@router.get("/fde/runs/{run_id}")
def run_detail(
    run_id: str,
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    run = fde_service.get_run(session, run_id)
    return {
        "run": fde_service.run_row(run),
        "events": fde_service.list_run_events(session, run),
    }


@router.get("/fde/acceptance")
def acceptance(
    session: Session = Depends(db_session),
    _principal: Principal = Depends(require_platform_operator),
) -> dict:
    return fde_service.acceptance_board(session)


# --------------------------------------------------------------------------
# CLI：实施令牌
# --------------------------------------------------------------------------


@router.post("/fde/runs")
def start_run(
    payload: RunIn,
    session: Session = Depends(db_session),
    scope: FdeTokenScope = Depends(fde_token),
) -> dict:
    fde_service.require_scope(scope, "runs:write")
    run = fde_service.start_run(
        session,
        scope.project,
        kind=payload.kind,
        mode=payload.mode,
        version_from=payload.version_from,
        version_to=payload.version_to,
        host_profile=payload.host_profile,
        summary=payload.summary,
    )
    session.commit()
    return {"run": fde_service.run_row(run)}


@router.post("/fde/runs/{run_id}/events")
def record_events(
    run_id: str,
    payload: EventsIn,
    session: Session = Depends(db_session),
    scope: FdeTokenScope = Depends(fde_token),
) -> dict:
    fde_service.require_scope(scope, "runs:write")
    run = _scoped_run(session, scope, run_id)
    result = fde_service.record_events(session, run, payload.events)
    session.commit()
    return result


@router.post("/fde/runs/{run_id}/finish")
def finish_run(
    run_id: str,
    payload: FinishIn,
    session: Session = Depends(db_session),
    scope: FdeTokenScope = Depends(fde_token),
) -> dict:
    fde_service.require_scope(scope, "runs:write")
    run = _scoped_run(session, scope, run_id)
    row = fde_service.finish_run(
        session,
        run,
        status=payload.status,
        exit_code=payload.exit_code,
        summary=payload.summary,
        report_path=payload.report_path,
        version_to=payload.version_to,
    )
    session.commit()
    return {"run": fde_service.run_row(row)}


@router.post("/fde/runs/{run_id}/snapshots")
def record_snapshot(
    run_id: str,
    payload: SnapshotIn,
    session: Session = Depends(db_session),
    scope: FdeTokenScope = Depends(fde_token),
) -> dict:
    fde_service.require_scope(scope, "runs:write")
    run = _scoped_run(session, scope, run_id)
    row = fde_service.record_snapshot(
        session,
        scope.project,
        path=payload.path,
        manifest_sha256=payload.manifest_sha256,
        run_id=run.id,
        size_bytes=payload.size_bytes,
        kind=payload.kind,
        note=payload.note,
    )
    session.commit()
    return {"snapshot": fde_service.snapshot_row(row)}


@router.post("/fde/runs/{run_id}/snapshots/{snapshot_id}/restored")
def snapshot_restored(
    run_id: str,
    snapshot_id: str,
    session: Session = Depends(db_session),
    scope: FdeTokenScope = Depends(fde_token),
) -> dict:
    fde_service.require_scope(scope, "runs:write")
    _scoped_run(session, scope, run_id)
    row = fde_service.mark_snapshot_restored(session, scope.project, snapshot_id)
    session.commit()
    return {"snapshot": fde_service.snapshot_row(row)}


@router.post("/fde/evidence")
def upload_evidence(
    payload: EvidenceIn,
    session: Session = Depends(db_session),
    scope: FdeTokenScope = Depends(fde_token),
) -> dict:
    fde_service.require_scope(scope, "evidence:write")
    row = fde_service.import_evidence(
        session,
        scope.project,
        kind=payload.kind,
        filename=payload.filename,
        sha256=payload.sha256,
        content=_decode_evidence(payload),
        summary=payload.summary,
        payload=payload.payload,
        run_id=payload.run_id,
        source="cli",
    )
    session.commit()
    return {"evidence": fde_service.evidence_row(row), "accepted": True}
