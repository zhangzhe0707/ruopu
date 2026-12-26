"""FDE 实施台账服务。

三条硬规则（都是交付审计会追问的点）：
  1) 阶段只能逐段向前推进，且推进必须携带可核对证据（引用或 sha256）。
     只改状态不交证据的请求一律 422，跳段/退段一律 409。
  2) 阶段出口看固定检查项：当前阶段的必检项未完成（done/waived）时不允许离开。
  3) 运行事件按 event_id 幂等；证据包按 sha256 校验，校验失败即拒收。

实施令牌与登录令牌分离：令牌只认项目范围，解析时显式跨租户查一次，
之后立刻收敛回该令牌自己的租户，不进入 current_principal 的语义。
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotFound, Unauthorized, ValidationError
from app.core.security import hash_password, new_id, verify_password
from app.core.tenant_context import TenantContext, attach, detach, system_scope
from app.models.base import utcnow
from app.models.fde import (
    FDE_ENGINE_STAGES,
    FDE_EVIDENCE_KINDS,
    FDE_RUN_KINDS,
    FDE_STAGE_LABELS,
    FDE_STAGES,
    FdeChecklistItem,
    FdeEvidence,
    FdeProject,
    FdeRun,
    FdeRunEvent,
    FdeSnapshot,
    FdeStageRecord,
    FdeToken,
)
from app.services import audit as audit_service

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EVENT_STATUSES = {"started", "succeeded", "failed", "skipped", "retrying"}
CHECKLIST_STATUSES = {"pending", "done", "waived"}
RUN_FINAL_STATUSES = {"succeeded", "failed", "aborted"}

# 每阶段的固定检查项：(key, 标题, 是否必检)
CHECKLIST_TEMPLATE: dict[str, tuple[tuple[str, str, bool], ...]] = {
    "assess": (
        ("env_preflight", "完成目标机与依赖体检", True),
        ("network_reachability", "模型端点与时钟可达", True),
        ("resource_baseline", "记录资源基线（CPU/内存/磁盘）", True),
        # 工程口径之外的两项：客户到底确认了什么、后来改了什么。
        # 都设为非必需——不给客户签单习惯的实施项目不该因此卡住阶段推进。
        ("requirement_confirmed", "需求确认单已签认（现状/目标/范围/验收口径）", False),
        ("change_log", "变更记录已维护（影响评估与处置）", False),
    ),
    "configure": (
        ("env_rendered", "渲染 .env.deploy 与入口配置", True),
        ("secrets_generated", "密钥生成且未落日志", True),
        ("proxy_registry", "代理与镜像源决策已记录", False),
    ),
    "deploy": (
        ("artifacts_ready", "镜像制品与离线包校验通过", True),
        ("data_layer", "数据库迁移与 RLS 自检通过", True),
        ("app_layer", "应用层服务健康", True),
        ("edge_entry", "入口与证书就绪", True),
    ),
    "accept": (
        ("smoke", "端到端冒烟通过", True),
        ("rls_verified", "行级安全隔离验证通过", True),
        ("owner_bootstrap", "首个管理员初始化完成", True),
        ("eval_gate", "评测集门禁达标（Recall@5 / 答案正确率不低于门槛与基线）", False),
    ),
    "handover": (
        ("creds", "管理员凭据与访问地址已交付", True),
        ("runbook", "运维手册与值班口径已交接", True),
        ("backup", "备份与恢复演练已留证", True),
    ),
    "ops": (
        ("monitoring", "监控与告警接入完成", True),
        ("upgrade_drill", "升级与回滚路径已演练", True),
    ),
}


@dataclass
class FdeTokenScope:
    """一次实施令牌调用解析出的范围（项目 + 令牌）。"""

    token: FdeToken
    project: FdeProject

    @property
    def scopes(self) -> set[str]:
        return {part.strip() for part in (self.token.scopes or "").split(",") if part.strip()}

    def has(self, scope: str) -> bool:
        return scope in self.scopes or "admin" in self.scopes


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _stage_label(stage: str) -> str:
    return FDE_STAGE_LABELS.get(stage, stage)


def _json(value: Any, fallback: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return json.dumps(fallback, ensure_ascii=False)


def _loads(text: str, fallback: Any) -> Any:
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return fallback


def _digest(text: str | bytes) -> str:
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(raw).hexdigest()


def _as_utc(value: datetime) -> datetime:
    """SQLite 取回的时间是 naive 的（按 UTC 写入），比较前统一成 aware。"""

    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _elapsed_ms(start: datetime | None, end: datetime | None) -> int:
    if not start or not end:
        return 0
    return max(0, int((_as_utc(end) - _as_utc(start)).total_seconds() * 1000))


# --------------------------------------------------------------------------
# 项目
# --------------------------------------------------------------------------


def _get_stage_record(session: Session, project_id: str, stage: str) -> FdeStageRecord | None:
    return session.scalar(
        select(FdeStageRecord).where(
            FdeStageRecord.tenant_id == _current_tenant(session),
            FdeStageRecord.project_id == project_id,
            FdeStageRecord.stage == stage,
        )
    )


def _seed_stages(session: Session, project: FdeProject, actor_id: str | None) -> None:
    now = utcnow()
    for index, stage in enumerate(FDE_STAGES):
        session.add(
            FdeStageRecord(
                id=new_id("fds"),
                tenant_id=project.tenant_id,
                project_id=project.id,
                stage=stage,
                status="in_progress" if index == 0 else "pending",
                actor_id=actor_id,
                entered_at=now if index == 0 else None,
            )
        )


def _seed_checklist(session: Session, project: FdeProject) -> None:
    for stage, items in CHECKLIST_TEMPLATE.items():
        for key, title, required in items:
            session.add(
                FdeChecklistItem(
                    id=new_id("fdc"),
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    stage=stage,
                    item_key=key,
                    title=title,
                    required=required,
                    status="pending",
                )
            )


def create_project(
    session: Session,
    *,
    code: str,
    customer_name: str,
    mode: str = "private",
    owner: str = "",
    target_host: str = "",
    host_profile: dict | None = None,
    note: str = "",
    actor_id: str | None = None,
) -> FdeProject:
    code = (code or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", code):
        raise ValidationError("项目代号只能是 2-63 位小写字母、数字与连字符")
    if mode not in {"private", "saas"}:
        raise ValidationError("mode 只能是 private 或 saas")
    if not customer_name.strip():
        raise ValidationError("客户名称不能为空")
    tenant_id = _current_tenant(session)
    # 表上的唯一约束是 (tenant_id, code)：同一代号在不同租户下允许重复。
    # 这里必须同口径按租户查，否则第二家实施团队永远用不了已存在的代号，
    # 而且能通过报错反推「别处有这个代号」。
    existing = session.scalar(
        select(FdeProject).where(FdeProject.tenant_id == tenant_id, FdeProject.code == code)
    )
    if existing:
        raise Conflict(f"项目代号 {code} 已存在")

    project = FdeProject(
        id=new_id("fdp"),
        tenant_id=tenant_id,
        code=code,
        customer_name=customer_name.strip(),
        mode=mode,
        stage=FDE_STAGES[0],
        status="active",
        owner=owner.strip(),
        target_host=target_host.strip(),
        host_profile_json=_json(host_profile or {}, {}),
        note=note.strip(),
    )
    session.add(project)
    # 先落父行：检查项与阶段记录都带 project_id 外键，SQLite 下外键是即时校验的。
    session.flush()
    _seed_stages(session, project, actor_id)
    _seed_checklist(session, project)
    session.flush()
    audit_service.log(
        session,
        action="fde.project.create",
        target=project.code,
        detail={"project_id": project.id, "mode": mode},
        actor_id=actor_id,
    )
    return project


def _current_tenant(session: Session) -> str:
    from app.core.tenant_context import require

    return require(session).tenant_id


def get_project(session: Session, project_id: str) -> FdeProject:
    project = session.get(FdeProject, project_id)
    # 主键直取绕过所有过滤：RLS 关闭时（SQLite、开发与离线验收）这是唯一防线。
    if not project or project.tenant_id != _current_tenant(session):
        raise NotFound("实施项目不存在")
    return project


def get_project_by_code(session: Session, code: str) -> FdeProject:
    project = session.scalar(
        select(FdeProject).where(
            FdeProject.tenant_id == _current_tenant(session), FdeProject.code == code
        )
    )
    if not project:
        raise NotFound(f"实施项目 {code} 不存在")
    return project


def list_projects(
    session: Session,
    *,
    keyword: str = "",
    stage: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    stmt = (
        select(FdeProject)
        .where(FdeProject.tenant_id == _current_tenant(session))
        .order_by(FdeProject.created_at.desc())
    )
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            FdeProject.code.ilike(like) | FdeProject.customer_name.ilike(like)
        )
    if stage:
        if stage not in FDE_STAGES:
            raise ValidationError(f"未知阶段：{stage}")
        stmt = stmt.where(FdeProject.stage == stage)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)))
    return {
        "items": [project_row(row) for row in rows],
        "total": int(total),
        "page": page,
        "page_size": page_size,
    }


def project_row(project: FdeProject) -> dict:
    return {
        "id": project.id,
        "code": project.code,
        "customer_name": project.customer_name,
        "mode": project.mode,
        "stage": project.stage,
        "stage_label": _stage_label(project.stage),
        "status": project.status,
        "owner": project.owner,
        "target_host": project.target_host,
        "host_profile": _loads(project.host_profile_json, {}),
        "current_version": project.current_version,
        "note": project.note,
        "created_at": _iso(project.created_at),
        "updated_at": _iso(project.updated_at),
    }


def project_detail(session: Session, project: FdeProject) -> dict:
    # 子表按 project_id 过滤已经等价，但入参是对象而不是 id：
    # 显式带上租户条件，才不会因为有人构造了一个别的租户的项目对象而串数据。
    tenant_id = project.tenant_id
    stages = {
        row.stage: row
        for row in session.scalars(
            select(FdeStageRecord).where(
                FdeStageRecord.tenant_id == tenant_id, FdeStageRecord.project_id == project.id
            )
        )
    }
    checklist = list(
        session.scalars(
            select(FdeChecklistItem)
            .where(
                FdeChecklistItem.tenant_id == tenant_id,
                FdeChecklistItem.project_id == project.id,
            )
            .order_by(FdeChecklistItem.created_at.asc())
        )
    )
    runs = list(
        session.scalars(
            select(FdeRun)
            .where(FdeRun.tenant_id == tenant_id, FdeRun.project_id == project.id)
            .order_by(FdeRun.created_at.desc())
            .limit(20)
        )
    )
    snapshots = list(
        session.scalars(
            select(FdeSnapshot)
            .where(FdeSnapshot.tenant_id == tenant_id, FdeSnapshot.project_id == project.id)
            .order_by(FdeSnapshot.created_at.desc())
            .limit(20)
        )
    )
    evidence = list(
        session.scalars(
            select(FdeEvidence)
            .where(FdeEvidence.tenant_id == tenant_id, FdeEvidence.project_id == project.id)
            .order_by(FdeEvidence.created_at.desc())
            .limit(50)
        )
    )
    tokens = list(
        session.scalars(
            select(FdeToken)
            .where(FdeToken.tenant_id == tenant_id, FdeToken.project_id == project.id)
            .order_by(FdeToken.created_at.desc())
        )
    )
    return {
        "project": project_row(project),
        "stages": [
            stage_row(stages[stage], project.stage)
            for stage in FDE_STAGES
            if stage in stages
        ],
        "checklist": [checklist_row(row) for row in checklist],
        "runs": [run_row(row) for row in runs],
        "snapshots": [snapshot_row(row) for row in snapshots],
        "evidence": [evidence_row(row) for row in evidence],
        "tokens": [token_row(row) for row in tokens],
    }


# --------------------------------------------------------------------------
# 阶段推进 / 回退 / 检查项
# --------------------------------------------------------------------------


def _required_pending(session: Session, project_id: str, stage: str) -> list[str]:
    rows = session.scalars(
        select(FdeChecklistItem).where(
            FdeChecklistItem.tenant_id == _current_tenant(session),
            FdeChecklistItem.project_id == project_id,
            FdeChecklistItem.stage == stage,
            FdeChecklistItem.required.is_(True),
            FdeChecklistItem.status.notin_(("done", "waived")),
        )
    )
    return [row.item_key for row in rows]


def advance_stage(
    session: Session,
    project: FdeProject,
    *,
    target: str,
    evidence_kind: str = "",
    evidence_ref: str = "",
    evidence_sha256: str = "",
    summary: str = "",
    note: str = "",
    actor_id: str | None = None,
) -> dict:
    if target not in FDE_STAGES:
        raise ValidationError(f"未知阶段：{target}")
    if project.status == "archived":
        raise Conflict("项目已归档，不能再推进阶段")
    if not evidence_kind or evidence_kind not in FDE_EVIDENCE_KINDS:
        raise ValidationError(
            "阶段推进必须携带证据：kind 取 preflight / deploy_log / acceptance / handover / ops_handover / bundle"
        )
    evidence_ref = evidence_ref.strip()
    evidence_sha256 = evidence_sha256.strip().lower()
    if not evidence_ref and not evidence_sha256:
        raise ValidationError("证据必须带可核对的引用（evidence_ref）或 sha256")
    if evidence_sha256 and not SHA256_RE.match(evidence_sha256):
        raise ValidationError("evidence_sha256 必须是 64 位十六进制")

    current_index = FDE_STAGES.index(project.stage) if project.stage in FDE_STAGES else -1
    target_index = FDE_STAGES.index(target)
    if target_index <= current_index:
        raise Conflict(
            f"阶段只能向前推进：当前 {_stage_label(project.stage)}，不能回到 {_stage_label(target)}；"
            "需要回退请用阶段回退接口并说明原因"
        )
    if target_index != current_index + 1:
        nxt = FDE_STAGES[current_index + 1] if current_index + 1 < len(FDE_STAGES) else ""
        raise Conflict(
            f"阶段不可跳跃：{_stage_label(project.stage)} 之后只能进入 {_stage_label(nxt)}，不能直接到 {_stage_label(target)}"
        )

    pending = _required_pending(session, project.id, project.stage)
    if pending:
        raise Conflict(
            f"{_stage_label(project.stage)} 的必检项尚未完成：{', '.join(pending)}（需 done 或 waived 并说明原因）"
        )

    digest = evidence_sha256 or _digest(evidence_ref)
    evidence = FdeEvidence(
        id=new_id("fdev"),
        tenant_id=project.tenant_id,
        project_id=project.id,
        kind=evidence_kind,
        filename=evidence_ref[:200],
        sha256=digest,
        size_bytes=0,
        source="stage_gate",
        summary=summary.strip()[:4000],
        payload_json=_json({"ref": evidence_ref, "stage": target}, {}),
    )
    session.add(evidence)

    now = utcnow()
    current_record = _get_stage_record(session, project.id, project.stage)
    if current_record:
        current_record.status = "done"
        current_record.evidence_id = evidence.id
        current_record.exited_at = now
        current_record.actor_id = actor_id
        if note.strip():
            current_record.note = (current_record.note + "\n" if current_record.note else "") + note.strip()
    target_record = _get_stage_record(session, project.id, target)
    if not target_record:
        target_record = FdeStageRecord(
            id=new_id("fds"),
            tenant_id=project.tenant_id,
            project_id=project.id,
            stage=target,
            status="in_progress",
            entered_at=now,
            actor_id=actor_id,
        )
        session.add(target_record)
    else:
        target_record.status = "in_progress"
        target_record.entered_at = now
        target_record.actor_id = actor_id

    previous_stage = project.stage
    project.stage = target
    if target_index == len(FDE_STAGES) - 1:
        # 进入最后一段即视为交付完成：保留 in_progress 会让「已完成」永远无法表达。
        target_record.status = "done"
        target_record.exited_at = now
        target_record.evidence_id = evidence.id
        project.status = "completed"

    audit_service.log(
        session,
        action="fde.stage.advance",
        target=project.code,
        detail={
            "from": previous_stage,
            "to": target,
            "evidence_kind": evidence_kind,
            "evidence_sha256": digest,
        },
        actor_id=actor_id,
    )
    session.flush()
    return {
        "project": project_row(project),
        "evidence": evidence_row(evidence),
    }


def rollback_stage(
    session: Session,
    project: FdeProject,
    *,
    target: str,
    reason: str,
    actor_id: str | None = None,
) -> dict:
    if target not in FDE_STAGES:
        raise ValidationError(f"未知阶段：{target}")
    if not reason.strip():
        raise ValidationError("回退阶段必须说明原因（会留痕到阶段记录与审计）")
    if project.status == "archived":
        raise Conflict("项目已归档，不能回退阶段")
    current_index = FDE_STAGES.index(project.stage) if project.stage in FDE_STAGES else -1
    target_index = FDE_STAGES.index(target)
    if target_index >= current_index:
        raise Conflict(
            f"回退目标必须早于当前阶段：当前 {_stage_label(project.stage)}，目标 {_stage_label(target)}"
        )

    now = utcnow()
    for stage in FDE_STAGES[target_index + 1 : current_index + 1]:
        record = _get_stage_record(session, project.id, stage)
        if not record:
            continue
        record.status = "pending"
        record.entered_at = None
        record.exited_at = None
    current_record = _get_stage_record(session, project.id, project.stage)
    if current_record:
        current_record.status = "rolled_back"
        current_record.note = (
            current_record.note + "\n" if current_record.note else ""
        ) + f"[回退到 {_stage_label(target)}] {reason.strip()}"
        current_record.actor_id = actor_id
    target_record = _get_stage_record(session, project.id, target)
    if target_record:
        target_record.status = "in_progress"
        target_record.entered_at = now
        target_record.exited_at = None
        target_record.actor_id = actor_id

    previous_stage = project.stage
    project.stage = target
    project.status = "active"
    audit_service.log(
        session,
        action="fde.stage.rollback",
        target=project.code,
        status="warn",
        detail={"from": previous_stage, "to": target, "reason": reason.strip()[:500]},
        actor_id=actor_id,
    )
    session.flush()
    return {"project": project_row(project)}


def update_checklist_item(
    session: Session,
    project: FdeProject,
    item_key: str,
    *,
    status: str,
    evidence_ref: str = "",
    note: str = "",
    actor_id: str | None = None,
) -> dict:
    if status not in CHECKLIST_STATUSES:
        raise ValidationError(f"检查项状态只能是 {', '.join(sorted(CHECKLIST_STATUSES))}")
    item = session.scalar(
        select(FdeChecklistItem).where(
            FdeChecklistItem.tenant_id == project.tenant_id,
            FdeChecklistItem.project_id == project.id,
            FdeChecklistItem.item_key == item_key,
        )
    )
    if not item:
        raise NotFound(f"检查项 {item_key} 不存在")
    if status == "done" and not (evidence_ref.strip() or item.evidence_ref):
        raise ValidationError("检查项标记完成必须提供 evidence_ref（可核对的证据引用）")
    if status == "waived" and not note.strip():
        raise ValidationError("豁免检查项必须说明原因")
    item.status = status
    if evidence_ref.strip():
        item.evidence_ref = evidence_ref.strip()[:200]
    if note.strip():
        item.note = note.strip()[:4000]
    audit_service.log(
        session,
        action="fde.checklist.update",
        target=f"{project.code}/{item_key}",
        detail={"status": status, "evidence_ref": item.evidence_ref},
        actor_id=actor_id,
    )
    session.flush()
    return checklist_row(item)


# --------------------------------------------------------------------------
# 运行与事件
# --------------------------------------------------------------------------


def start_run(
    session: Session,
    project: FdeProject,
    *,
    kind: str,
    mode: str = "",
    version_from: str = "",
    version_to: str = "",
    host_profile: dict | None = None,
    summary: str = "",
) -> FdeRun:
    if kind not in FDE_RUN_KINDS:
        raise ValidationError(f"运行类型只能是 {', '.join(FDE_RUN_KINDS)}")
    if project.status == "archived":
        raise Conflict("项目已归档，不能创建运行")
    row = FdeRun(
        id=new_id("fdr"),
        tenant_id=project.tenant_id,
        project_id=project.id,
        kind=kind,
        status="running",
        mode=mode or project.mode,
        current_stage="",
        version_from=version_from.strip()[:64],
        version_to=version_to.strip()[:64],
        summary=summary.strip()[:4000],
        host_profile_json=_json(host_profile or {}, {}),
        started_at=utcnow(),
    )
    session.add(row)
    session.flush()
    audit_service.log(
        session,
        action="fde.run.start",
        target=f"{project.code}/{row.id}",
        detail={"kind": kind, "version_from": row.version_from, "version_to": row.version_to},
    )
    return row


def get_run(session: Session, run_id: str) -> FdeRun:
    row = session.get(FdeRun, run_id)
    # 与 get_project 同口径：裸主键直取必须自己校验租户，不能指望 RLS 一定开着。
    if not row or row.tenant_id != _current_tenant(session):
        raise NotFound("部署运行不存在")
    return row


def record_events(session: Session, run: FdeRun, events: Iterable[dict]) -> dict:
    if run.status in RUN_FINAL_STATUSES:
        raise Conflict(f"运行已结束（{run.status}），不能再上报事件")
    items = list(events)
    if not items:
        raise ValidationError("事件列表不能为空")
    if len(items) > 200:
        raise ValidationError("单次最多上报 200 条事件")

    seen: set[str] = set()
    normalised: list[dict] = []
    for raw in items:
        event_id = str(raw.get("event_id") or "").strip()
        if not event_id:
            raise ValidationError("每条事件都必须带 event_id（用于幂等）")
        if event_id in seen:
            raise ValidationError(f"同一批次内 event_id 重复：{event_id}")
        seen.add(event_id)
        stage = str(raw.get("stage") or "").strip()
        if stage and stage not in FDE_ENGINE_STAGES:
            raise ValidationError(f"未知引擎阶段：{stage}")
        status = str(raw.get("status") or "").strip()
        if status not in EVENT_STATUSES:
            raise ValidationError(f"事件状态只能是 {', '.join(sorted(EVENT_STATUSES))}")
        normalised.append(
            {
                "event_id": event_id[:96],
                "stage": stage[:24],
                "status": status,
                "attempt": int(raw.get("attempt") or 1),
                "duration_ms": int(raw.get("duration_ms") or 0),
                "log_digest": str(raw.get("log_digest") or "")[:128],
                "blocker": str(raw.get("blocker") or "")[:300],
                "payload": raw.get("payload") or {},
                "occurred_at_ms": int(raw.get("occurred_at_ms") or 0),
            }
        )

    existing = set(
        session.scalars(
            select(FdeRunEvent.event_id).where(
                FdeRunEvent.run_id == run.id,
                FdeRunEvent.event_id.in_([item["event_id"] for item in normalised]),
            )
        )
    )
    duplicates: list[str] = []
    accepted = 0
    latest_stage = ""
    failure: dict | None = None
    for item in normalised:
        if item["event_id"] in existing:
            duplicates.append(item["event_id"])
            continue
        session.add(
            FdeRunEvent(
                id=new_id("fdee"),
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                run_id=run.id,
                event_id=item["event_id"],
                stage=item["stage"],
                status=item["status"],
                attempt=item["attempt"],
                duration_ms=item["duration_ms"],
                log_digest=item["log_digest"],
                blocker=item["blocker"],
                payload_json=_json(item["payload"], {}),
                occurred_at_ms=item["occurred_at_ms"],
                received_at=utcnow(),
            )
        )
        accepted += 1
        if item["stage"]:
            latest_stage = item["stage"]
        if item["status"] == "failed":
            failure = item

    if latest_stage:
        run.current_stage = latest_stage
    if failure:
        run.status = "failed"
        run.summary = (run.summary + "\n" if run.summary else "") + (
            f"[{failure['stage'] or 'unknown'}] {failure['blocker'] or '执行失败'}"
        )
        run.finished_at = utcnow()
        run.duration_ms = _elapsed_ms(run.started_at, run.finished_at)
    session.flush()
    return {
        "accepted": accepted,
        "duplicates": duplicates,
        "run_status": run.status,
        "current_stage": run.current_stage,
    }


def finish_run(
    session: Session,
    run: FdeRun,
    *,
    status: str,
    exit_code: int | None = None,
    summary: str = "",
    report_path: str = "",
    version_to: str = "",
) -> FdeRun:
    if status not in RUN_FINAL_STATUSES:
        raise ValidationError(f"结束状态只能是 {', '.join(sorted(RUN_FINAL_STATUSES))}")
    if run.status in RUN_FINAL_STATUSES:
        if run.status == status:
            return run
        raise Conflict(f"运行已以 {run.status} 结束，不能再改为 {status}")
    run.status = status
    run.exit_code = exit_code
    if summary.strip():
        run.summary = (run.summary + "\n" if run.summary else "") + summary.strip()[:4000]
    if report_path.strip():
        run.report_path = report_path.strip()[:300]
    if version_to.strip():
        run.version_to = version_to.strip()[:64]
    run.finished_at = utcnow()
    run.duration_ms = _elapsed_ms(run.started_at, run.finished_at)
    project = session.get(FdeProject, run.project_id)
    if project and project.tenant_id != run.tenant_id:
        # 运行挂在别的租户项目下：不据此改写对方项目的版本号。
        project = None
    if project and status == "succeeded" and run.version_to:
        project.current_version = run.version_to
    audit_service.log(
        session,
        action="fde.run.finish",
        target=f"{project.code if project else run.project_id}/{run.id}",
        status="ok" if status == "succeeded" else "warn",
        detail={"kind": run.kind, "status": status, "exit_code": exit_code, "version_to": run.version_to},
    )
    session.flush()
    return run


def record_snapshot(
    session: Session,
    project: FdeProject,
    *,
    path: str,
    manifest_sha256: str,
    run_id: str | None = None,
    size_bytes: int = 0,
    kind: str = "pre_stage",
    note: str = "",
) -> FdeSnapshot:
    path = (path or "").strip()
    digest = (manifest_sha256 or "").strip().lower()
    if not path:
        raise ValidationError("快照路径不能为空")
    if not SHA256_RE.match(digest):
        raise ValidationError("快照清单校验和必须是 64 位十六进制 sha256")
    if kind not in {"pre_stage", "upgrade", "rollback", "manual"}:
        raise ValidationError("快照类型只能是 pre_stage / upgrade / rollback / manual")
    row = FdeSnapshot(
        id=new_id("fdsnap"),
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run_id,
        kind=kind,
        path=path[:300],
        manifest_sha256=digest,
        size_bytes=int(size_bytes or 0),
        status="ready",
        note=note.strip()[:4000],
    )
    session.add(row)
    session.flush()
    return row


def mark_snapshot_restored(session: Session, project: FdeProject, snapshot_id: str) -> FdeSnapshot:
    row = session.get(FdeSnapshot, snapshot_id)
    if not row or row.project_id != project.id or row.tenant_id != project.tenant_id:
        raise NotFound("快照不存在")
    row.status = "restored"
    row.restored_at = utcnow()
    session.flush()
    return row


# --------------------------------------------------------------------------
# 令牌
# --------------------------------------------------------------------------


def issue_token(
    session: Session,
    project: FdeProject,
    *,
    name: str = "",
    scopes: str = "runs:write,evidence:write",
    expires_in_days: int | None = 30,
) -> tuple[FdeToken, str]:
    prefix = secrets.token_hex(5)
    secret = secrets.token_hex(24)
    plaintext = f"fde_{prefix}_{secret}"
    token_hash, salt = hash_password(plaintext)
    row = FdeToken(
        id=new_id("fdt"),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name.strip()[:120] or f"{project.code} 实施令牌",
        prefix=prefix,
        token_hash=token_hash,
        token_salt=salt,
        scopes=(scopes or "runs:write,evidence:write").strip()[:300],
        status="active",
        expires_at=utcnow() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    session.add(row)
    session.flush()
    audit_service.log(
        session,
        action="fde.token.issue",
        target=f"{project.code}/{row.prefix}",
        detail={"scopes": row.scopes, "expires_in_days": expires_in_days},
    )
    return row, plaintext


def revoke_token(
    session: Session, project: FdeProject, token_id: str, *, reason: str = ""
) -> FdeToken:
    row = session.get(FdeToken, token_id)
    if not row or row.project_id != project.id or row.tenant_id != project.tenant_id:
        raise NotFound("实施令牌不存在")
    if row.status != "revoked":
        row.status = "revoked"
        row.revoked_at = utcnow()
        row.revoked_reason = reason.strip()[:300]
        audit_service.log(
            session,
            action="fde.token.revoke",
            target=f"{project.code}/{row.prefix}",
            status="warn",
            detail={"reason": row.revoked_reason},
        )
    session.flush()
    return row


def attach_token(session: Session, plaintext: str) -> FdeTokenScope:
    """解析实施令牌并把会话收敛到令牌所属租户。

    令牌本身全局唯一且解析前不知道租户，这一步必须显式跨租户（与 API Key 同一口径）；
    校验通过后立刻 attach，后续查询全部走租户策略。
    """

    parts = str(plaintext or "").strip().split("_")
    if len(parts) != 3 or parts[0] != "fde" or not parts[1] or not parts[2]:
        raise Unauthorized("实施令牌格式不正确（应为 fde_<prefix>_<secret>）")
    prefix = parts[1]
    with system_scope(session, "fde_token_lookup"):
        # tenant-scoped-by: 令牌前缀全局唯一，解析前无从知道属于哪个租户；
        # 这是与 API Key 同一口径的「先定位再收敛」。校验通过后立刻 attach 到
        # 令牌自己的租户，下面的所有查询都回到租户内。
        row = session.scalar(select(FdeToken).where(FdeToken.prefix == prefix))
        if not row or not verify_password(plaintext.strip(), row.token_hash, row.token_salt):
            raise Unauthorized("实施令牌无效")
        if row.status != "active":
            raise Unauthorized(f"实施令牌已{('吊销' if row.status == 'revoked' else '失效')}")
        if row.expires_at and _as_utc(row.expires_at) <= utcnow():
            raise Unauthorized("实施令牌已过期")
        tenant_id = row.tenant_id
        project_id = row.project_id

    attach(session, TenantContext(tenant_id=tenant_id, user_id=None, role="member", via="fde_token"))
    try:
        project = session.get(FdeProject, project_id)
        if not project or project.tenant_id != tenant_id:
            raise Unauthorized("实施令牌关联的项目不存在")
        if project.status == "archived":
            raise Forbidden("实施项目已归档")
        row.last_used_at = utcnow()
        session.flush()
    except Exception:
        detach(session)
        raise
    return FdeTokenScope(token=row, project=project)


def require_scope(scope: FdeTokenScope, name: str) -> None:
    if not scope.has(name):
        raise Forbidden(f"实施令牌缺少 {name} 权限")


# --------------------------------------------------------------------------
# 证据
# --------------------------------------------------------------------------


def import_evidence(
    session: Session,
    project: FdeProject,
    *,
    kind: str,
    filename: str,
    sha256: str,
    content: bytes,
    summary: str = "",
    payload: dict | None = None,
    run_id: str | None = None,
    source: str = "operator",
) -> FdeEvidence:
    if kind not in FDE_EVIDENCE_KINDS:
        raise ValidationError(
            "证据类型只能是 " + " / ".join(FDE_EVIDENCE_KINDS)
        )
    provided = (sha256 or "").strip().lower()
    if not SHA256_RE.match(provided):
        raise ValidationError("证据包必须提供 64 位十六进制 sha256")
    actual = hashlib.sha256(content or b"").hexdigest()
    if actual != provided:
        raise ValidationError(
            "证据包校验失败：sha256 不匹配，已拒收",
            detail={"expected": provided, "actual": actual},
            code="evidence_digest_mismatch",
        )
    if run_id:
        run = session.get(FdeRun, run_id)
        if not run or run.project_id != project.id or run.tenant_id != project.tenant_id:
            raise NotFound("证据引用的部署运行不存在")
    row = FdeEvidence(
        id=new_id("fdev"),
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run_id,
        kind=kind,
        filename=(filename or "evidence.bin")[:200],
        sha256=provided,
        size_bytes=len(content or b""),
        source=source[:24],
        summary=summary.strip()[:4000],
        payload_json=_json(payload or {}, {}),
    )
    session.add(row)
    session.flush()
    audit_service.log(
        session,
        action="fde.evidence.import",
        target=project.code,
        detail={"kind": kind, "sha256": provided, "bytes": row.size_bytes, "source": source},
    )
    return row


# --------------------------------------------------------------------------
# 序列化与看板
# --------------------------------------------------------------------------


def stage_row(record: FdeStageRecord, current_stage: str) -> dict:
    return {
        "stage": record.stage,
        "label": _stage_label(record.stage),
        "status": record.status,
        "is_current": record.stage == current_stage,
        "evidence_id": record.evidence_id,
        "note": record.note,
        "entered_at": _iso(record.entered_at),
        "exited_at": _iso(record.exited_at),
    }


def checklist_row(item: FdeChecklistItem) -> dict:
    return {
        "key": item.item_key,
        "stage": item.stage,
        "title": item.title,
        "required": item.required,
        "status": item.status,
        "evidence_ref": item.evidence_ref,
        "note": item.note,
        "updated_at": _iso(item.updated_at),
    }


def run_row(run: FdeRun) -> dict:
    return {
        "id": run.id,
        "kind": run.kind,
        "status": run.status,
        "mode": run.mode,
        "current_stage": run.current_stage,
        "version_from": run.version_from,
        "version_to": run.version_to,
        "exit_code": run.exit_code,
        "duration_ms": run.duration_ms,
        "snapshot_id": run.snapshot_id,
        "report_path": run.report_path,
        "summary": run.summary,
        "host_profile": _loads(run.host_profile_json, {}),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
    }


def event_row(event: FdeRunEvent) -> dict:
    return {
        "event_id": event.event_id,
        "stage": event.stage,
        "status": event.status,
        "attempt": event.attempt,
        "duration_ms": event.duration_ms,
        "log_digest": event.log_digest,
        "blocker": event.blocker,
        "payload": _loads(event.payload_json, {}),
        "occurred_at_ms": event.occurred_at_ms,
    }


def snapshot_row(row: FdeSnapshot) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "kind": row.kind,
        "path": row.path,
        "manifest_sha256": row.manifest_sha256,
        "size_bytes": row.size_bytes,
        "status": row.status,
        "note": row.note,
        "created_at": _iso(row.created_at),
        "restored_at": _iso(row.restored_at),
    }


def token_row(row: FdeToken) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scopes": [part for part in (row.scopes or "").split(",") if part],
        "status": row.status,
        "expires_at": _iso(row.expires_at),
        "last_used_at": _iso(row.last_used_at),
        "revoked_at": _iso(row.revoked_at),
        "revoked_reason": row.revoked_reason,
        "created_at": _iso(row.created_at),
    }


def evidence_row(row: FdeEvidence) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "kind": row.kind,
        "filename": row.filename,
        "sha256": row.sha256,
        "size_bytes": row.size_bytes,
        "source": row.source,
        "summary": row.summary,
        "created_at": _iso(row.created_at),
    }


def acceptance_board(session: Session) -> dict:
    # 看板是「本租户的实施全景」，四个聚合都得按租户算；
    # 少一处就会把别家的项目数、待办数、失败运行混进来。
    tenant_id = _current_tenant(session)
    projects = list(session.scalars(select(FdeProject).where(FdeProject.tenant_id == tenant_id)))
    by_stage = {stage: 0 for stage in FDE_STAGES}
    for project in projects:
        if project.stage in by_stage:
            by_stage[project.stage] += 1
    pending_required = session.scalar(
        select(func.count())
        .select_from(FdeChecklistItem)
        .where(
            FdeChecklistItem.tenant_id == tenant_id,
            FdeChecklistItem.required.is_(True),
            FdeChecklistItem.status.notin_(("done", "waived")),
        )
    )
    failed_runs = session.scalar(
        select(func.count())
        .select_from(FdeRun)
        .where(FdeRun.tenant_id == tenant_id, FdeRun.status == "failed")
    )
    recent_runs = list(
        session.scalars(
            select(FdeRun)
            .where(FdeRun.tenant_id == tenant_id)
            .order_by(FdeRun.created_at.desc())
            .limit(10)
        )
    )
    evidence_count = (
        session.scalar(
            select(func.count())
            .select_from(FdeEvidence)
            .where(FdeEvidence.tenant_id == tenant_id)
        )
        or 0
    )
    return {
        "projects": {
            "total": len(projects),
            "completed": sum(1 for project in projects if project.status == "completed"),
            "by_stage": [
                {"stage": stage, "label": _stage_label(stage), "count": by_stage[stage]}
                for stage in FDE_STAGES
            ],
        },
        "checklist": {"pending_required": int(pending_required or 0)},
        "runs": {
            "failed": int(failed_runs or 0),
            "recent": [run_row(row) for row in recent_runs],
        },
        "evidence": {"total": int(evidence_count)},
    }


def list_run_events(session: Session, run: FdeRun) -> list[dict]:
    rows = session.scalars(
        select(FdeRunEvent)
        .where(FdeRunEvent.tenant_id == run.tenant_id, FdeRunEvent.run_id == run.id)
        .order_by(FdeRunEvent.occurred_at_ms.asc(), FdeRunEvent.received_at.asc())
    )
    return [event_row(row) for row in rows]
