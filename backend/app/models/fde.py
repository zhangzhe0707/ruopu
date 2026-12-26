"""FDE 实施台账：项目、阶段、检查项、部署运行、事件、快照、令牌与证据。

所有表都带 tenant_id，交给既有 RLS 循环（migrations/postgresql/optional/008_rls.sql）
统一接管；迁移之后需要重跑 `scripts/pg_rls_setup.py --apply` 才会生成新策略。

阶段模型是固定的六段，顺序即业务顺序；服务层据此拒绝跳跃与无证据推进。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin

# 六阶段：评估 → 配置 → 部署 → 验收 → 交付 → 运维交接
FDE_STAGES: tuple[str, ...] = ("assess", "configure", "deploy", "accept", "handover", "ops")
FDE_STAGE_LABELS: dict[str, str] = {
    "assess": "评估",
    "configure": "配置",
    "deploy": "部署",
    "accept": "验收",
    "handover": "交付",
    "ops": "运维交接",
}
# 阶段推进可接受的证据类型：体检结果、部署日志摘要、验收用例结果，外加交付/交接材料。
FDE_EVIDENCE_KINDS: tuple[str, ...] = (
    "preflight",
    "deploy_log",
    "acceptance",
    # 评测集运行结果：证明「客户的问题答得准」，而不只是「服务起得来」。
    "eval_run",
    "handover",
    "ops_handover",
    "bundle",
)
# 部署运行类型：首装、升级、补丁、回滚
FDE_RUN_KINDS: tuple[str, ...] = ("install", "upgrade", "patch", "rollback")
FDE_RUN_STATUSES: tuple[str, ...] = ("running", "succeeded", "failed", "aborted")
# 引擎阶段（与六阶段台账不同：这里是单次部署内部的执行段）
FDE_ENGINE_STAGES: tuple[str, ...] = ("preflight", "artifacts", "data", "app", "edge", "verify")


class FdeProject(Base, IdMixin, TimestampMixin):
    """一个客户实施项目。tenant_id 为平台运营租户。"""

    __tablename__ = "fde_projects"
    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_fde_project_code"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    customer_name: Mapped[str] = mapped_column(String(160), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="private", nullable=False)
    stage: Mapped[str] = mapped_column(String(24), default=FDE_STAGES[0], nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    target_host: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    host_profile_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    current_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class FdeStageRecord(Base, IdMixin, TimestampMixin):
    """六阶段逐段台账：状态、进出口条件与所依据的证据。"""

    __tablename__ = "fde_stage_records"
    __table_args__ = (UniqueConstraint("project_id", "stage", name="uq_fde_stage"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    evidence_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FdeChecklistItem(Base, IdMixin, TimestampMixin):
    """阶段内的固定检查项（按项目复制一份，记录完成情况）。"""

    __tablename__ = "fde_checklist_items"
    __table_args__ = (UniqueConstraint("project_id", "item_key", name="uq_fde_checklist_key"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    item_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    evidence_ref: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class FdeRun(Base, IdMixin, TimestampMixin):
    """一次部署运行：install / upgrade / patch / rollback。"""

    __tablename__ = "fde_runs"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="running", nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(16), default="private", nullable=False)
    current_stage: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    version_from: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    version_to: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    report_path: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    host_profile_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FdeRunEvent(Base, IdMixin):
    """阶段事件：按 event_id 幂等，重复上报不产生新行。"""

    __tablename__ = "fde_run_events"
    __table_args__ = (UniqueConstraint("run_id", "event_id", name="uq_fde_event"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[str] = mapped_column(String(96), nullable=False)
    stage: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    log_digest: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    blocker: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # 毫秒时间戳（如 1798…）超出 32 位整数范围：PostgreSQL 的 INTEGER 上限约 21 亿，
    # SQLite 不校验整数宽度，所以只有真库能发现。必须用 BIGINT。
    occurred_at_ms: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FdeSnapshot(Base, IdMixin, TimestampMixin):
    """部署前快照的记录（文件本体在目标机 fde/state/snapshots 下）。"""

    __tablename__ = "fde_snapshots"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(24), default="pre_stage", nullable=False)
    path: Mapped[str] = mapped_column(String(300), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="ready", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FdeToken(Base, IdMixin, TimestampMixin):
    """实施令牌：只存哈希与盐，明文仅在创建时返回一次；按项目限定范围。"""

    __tablename__ = "fde_tokens"
    __table_args__ = (UniqueConstraint("prefix", name="uq_fde_token_prefix"),)

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    prefix: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    token_salt: Mapped[str] = mapped_column(String(64), nullable=False)
    scopes: Mapped[str] = mapped_column(String(300), default="runs:write,evidence:write", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)


class FdeEvidence(Base, IdMixin, TimestampMixin):
    """证据：阶段推进依据与 CLI 导入的证据包，均记录 sha256 供复核。"""

    __tablename__ = "fde_evidence"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("fde_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="operator", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
