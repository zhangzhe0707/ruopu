"""数据源接入能力域服务（FR-DS-001..010）。

本机真实边界（与证据文件口径一致，不在代码里夸大）：
- 文件/目录浏览、全量与增量同步在本机真实执行：读盘、算指纹、入库为文档、写快照与血缘。
- 关系库连接用 SQLAlchemy 真实 connect；缺少驱动（如 psycopg）时如实返回「驱动未安装」。
- 对象存储（S3）与 OA/ERP 只交付连接器骨架与配置校验；本机无 boto3 与客户系统凭据，
  测试结果一律标注「未在真实环境验证」，不伪装连通。
- 网页抓取经可注入 fetcher：默认真实 httpx，测试注入本地替身；抓取之后的解析、入库、
  血缘与审计仍走真实代码。
- `set_ingest_hook` 是故障注入口，仅用于演练死信与重放，默认不生效。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import func, select, text as sql_text
from sqlalchemy.orm import Session

from app.core.errors import (
    Conflict,
    NotFound,
    QuotaExceeded,
    Unauthorized,
    ValidationError,
)
from app.core.security import new_id
from app.core.tenant_context import TenantContext, bound, require, require_role, system_scope
from app.models.datasource import (
    ConnectorKind,
    CrawlJob,
    DataSource,
    DataSourceConnector,
    InboundEndpoint,
    SourceAclMapping,
    SourceHealth,
    SourceLineage,
    SourceSnapshot,
    SyncDeadLetter,
    SyncJob,
    SyncRun,
)
from app.models.doc import DocMetadata
from app.models.knowledge import Document
from app.services import knowledge

LEVELS = ("public", "internal", "confidential", "secret")
LEVEL_ORDER = {name: index for index, name in enumerate(LEVELS)}
SOURCE_KINDS = ("file", "object", "db", "oa", "api", "web")
CONNECTOR_KINDS = SOURCE_KINDS
CONNECT_MODES = ("pull", "push")
SYNC_MODES = ("manual", "scheduled")
SOURCE_STATUSES = ("active", "disabled", "archived")
JOB_MODES = ("full", "incremental")
TRANSPORTS = ("rest", "event", "db_view", "file", "s3", "sql")

MAX_INGEST_BYTES = 8 * 1024 * 1024
MAX_DEAD_PAYLOAD = 200 * 1024
MAX_BROWSE_ENTRIES = 500
MAX_CRAWL_PAGES = 5
OBJECT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

_FETCHER: Callable[[str], tuple[int, str]] | None = None
_INGEST_HOOK: Callable[[str], None] | None = None


def set_fetcher(fetcher: Callable[[str], tuple[int, str]] | None) -> None:
    """注入网页抓取实现：测试用本地替身，生产走默认 httpx。"""

    global _FETCHER
    _FETCHER = fetcher


def set_ingest_hook(hook: Callable[[str], None] | None) -> None:
    """故障注入口：raising 一次即可制造死信，用于演练重放；默认关闭。"""

    global _INGEST_HOOK
    _INGEST_HOOK = hook


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _audit(session: Session, action: str, target: str = "", detail: Any = None, status: str = "ok") -> None:
    from app.services import audit as audit_service

    audit_service.log(session, action=action, target=target, detail=detail or {}, status=status)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _load(raw: str, fallback: Any) -> Any:
    try:
        parsed = json.loads(raw or "")
    except (ValueError, TypeError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _level(value: str, *, field: str = "数据等级") -> str:
    text_value = str(value or "").strip().lower()
    if text_value not in LEVELS:
        raise ValidationError(f"{field}只能是 {'、'.join(LEVELS)}")
    return text_value


def _source(session: Session, source_id: str, *, role: str = "member") -> DataSource:
    require_role(session, role)
    context = require(session)
    row = session.scalars(
        select(DataSource).where(DataSource.tenant_id == context.tenant_id, DataSource.id == source_id)
    ).first()
    if row is None:
        raise NotFound("数据源不存在")
    return row


def _connector(session: Session, source_id: str) -> DataSourceConnector | None:
    context = require(session)
    return session.scalars(
        select(DataSourceConnector)
        .where(
            DataSourceConnector.tenant_id == context.tenant_id,
            DataSourceConnector.source_id == source_id,
        )
        .order_by(DataSourceConnector.created_at.asc())
    ).first()


def _health(session: Session, source_id: str) -> SourceHealth | None:
    context = require(session)
    return session.scalars(
        select(SourceHealth).where(SourceHealth.tenant_id == context.tenant_id, SourceHealth.source_id == source_id)
    ).first()


def _effective_config(source: DataSource, connector: DataSourceConnector | None) -> dict:
    merged = _load(source.config, {})
    if connector is not None:
        merged.update(_load(connector.config, {}))
    return merged


# ---------------------------------------------------------------- FR-DS-001

def source_row(session: Session, row: DataSource) -> dict:
    connector = _connector(session, row.id)
    health = _health(session, row.id)
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind,
        "owner": row.owner,
        "data_level": row.data_level,
        "connect_mode": row.connect_mode,
        "sync_mode": row.sync_mode,
        "auth_basis": row.auth_basis,
        "config": _load(row.config, {}),
        "status": row.status,
        "last_cursor": row.last_cursor,
        "last_synced_at": row.last_synced_at.isoformat() if row.last_synced_at else None,
        "connector": (
            {
                "id": connector.id,
                "kind": connector.kind,
                "config": _load(connector.config, {}),
                "last_test_at": connector.last_test_at.isoformat() if connector.last_test_at else None,
                "last_test_ok": connector.last_test_ok,
                "last_test_detail": connector.last_test_detail,
            }
            if connector
            else None
        ),
        "health": (
            {
                "status": health.status,
                "last_success_at": health.last_success_at.isoformat() if health.last_success_at else None,
                "last_error": health.last_error,
                "failure_streak": health.failure_streak,
            }
            if health
            else None
        ),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def create_source(
    session: Session,
    *,
    name: str,
    kind: str = "file",
    owner: str = "",
    data_level: str = "internal",
    connect_mode: str = "pull",
    sync_mode: str = "manual",
    auth_basis: str = "",
    config: dict | None = None,
) -> dict:
    require_role(session, "admin")
    context = require(session)
    title = str(name or "").strip()
    if not title:
        raise ValidationError("数据源名称不能为空")
    if kind not in SOURCE_KINDS:
        raise ValidationError(f"数据源类型只能是 {'、'.join(SOURCE_KINDS)}")
    if connect_mode not in CONNECT_MODES:
        raise ValidationError("连接方式只能是 pull 或 push")
    if sync_mode not in SYNC_MODES:
        raise ValidationError("同步方式只能是 manual 或 scheduled")
    if not str(auth_basis or "").strip():
        # 授权依据不全不允许启用（FR-DS-001 异常分支），在创建时就拦住，避免留下无法启用的数据源
        raise ValidationError("授权依据不能为空：请填写数据来源与使用授权说明")
    level = _level(data_level)

    duplicate = session.scalars(
        select(DataSource).where(DataSource.tenant_id == context.tenant_id, DataSource.name == title)
    ).first()
    if duplicate is not None:
        raise Conflict("同名数据源已存在")

    row = DataSource(
        id=new_id("src"),
        tenant_id=context.tenant_id,
        name=title[:160],
        kind=kind,
        owner=str(owner or context.user_id)[:80],
        data_level=level,
        connect_mode=connect_mode,
        sync_mode=sync_mode,
        auth_basis=str(auth_basis).strip()[:200],
        config=_dump(config or {}),
        status="active",
        created_by=context.user_id or "",
    )
    session.add(row)
    session.flush()
    _audit(
        session,
        "datasource.create",
        target=row.name,
        detail={"id": row.id, "kind": kind, "data_level": level, "connect_mode": connect_mode},
    )
    return source_row(session, row)


def list_sources(session: Session, *, keyword: str = "", status: str = "") -> list[dict]:
    require_role(session, "member")
    context = require(session)
    stmt = select(DataSource).where(DataSource.tenant_id == context.tenant_id)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(DataSource.name.like(like))
    if status:
        if status not in SOURCE_STATUSES:
            raise ValidationError("状态只能是 active、disabled 或 archived")
        stmt = stmt.where(DataSource.status == status)
    rows = session.scalars(stmt.order_by(DataSource.created_at.desc())).all()
    return [source_row(session, row) for row in rows]


def get_source(session: Session, source_id: str) -> dict:
    return source_row(session, _source(session, source_id, role="member"))


def update_source(
    session: Session,
    source_id: str,
    *,
    name: str | None = None,
    owner: str | None = None,
    data_level: str | None = None,
    sync_mode: str | None = None,
    auth_basis: str | None = None,
    config: dict | None = None,
) -> dict:
    row = _source(session, source_id, role="admin")
    context = require(session)
    if name is not None:
        title = str(name).strip()
        if not title:
            raise ValidationError("数据源名称不能为空")
        clash = session.scalars(
            select(DataSource).where(
                DataSource.tenant_id == context.tenant_id,
                DataSource.name == title[:160],
                DataSource.id != row.id,
            )
        ).first()
        if clash is not None:
            raise Conflict("同名数据源已存在")
        row.name = title[:160]
    if owner is not None:
        row.owner = str(owner)[:80]
    if data_level is not None:
        level = _level(data_level)
        if LEVEL_ORDER[level] < LEVEL_ORDER[row.data_level]:
            # BR-003：等级只能上调，不能随意下调
            raise ValidationError("数据等级只能上调，不能下调")
        row.data_level = level
    if sync_mode is not None:
        if sync_mode not in SYNC_MODES:
            raise ValidationError("同步方式只能是 manual 或 scheduled")
        row.sync_mode = sync_mode
    if auth_basis is not None:
        if not str(auth_basis).strip():
            raise ValidationError("授权依据不能为空")
        row.auth_basis = str(auth_basis).strip()[:200]
    if config is not None:
        row.config = _dump(config)
    session.flush()
    _audit(session, "datasource.update", target=row.name, detail={"id": row.id})
    return source_row(session, row)


def set_status(session: Session, source_id: str, *, status: str) -> dict:
    row = _source(session, source_id, role="admin")
    target = str(status or "").strip().lower()
    if target not in SOURCE_STATUSES:
        raise ValidationError("状态只能是 active、disabled 或 archived")
    if row.status == "archived":
        raise Conflict("已归档的数据源不能再变更状态")
    if target == "active" and not row.auth_basis.strip():
        raise ValidationError("授权依据不全，不能启用")
    before = row.status
    row.status = target
    session.flush()
    _audit(
        session,
        "datasource.status",
        target=row.name,
        detail={"id": row.id, "from": before, "to": target},
    )
    return source_row(session, row)


# ---------------------------------------------------------------- FR-DS-002

def _validate_connector_config(kind: str, config: dict) -> None:
    if not isinstance(config, dict) or not config:
        raise ValidationError("连接配置不能为空")
    if kind == "db":
        if not str(config.get("dsn") or "").strip():
            raise ValidationError("关系库连接需要 dsn")
        if not str(config.get("target") or "").strip():
            raise ValidationError("关系库连接需要 target（表名或视图名）")
        if "fields" in config and not isinstance(config["fields"], list):
            raise ValidationError("fields 必须是字段名数组")
    elif kind == "file":
        if not str(config.get("root") or "").strip():
            raise ValidationError("文件数据源需要 root（目录路径）")
    elif kind == "object":
        if not str(config.get("bucket") or "").strip():
            raise ValidationError("对象存储需要 bucket")
    elif kind == "oa":
        transport = str(config.get("transport") or "").strip().lower()
        if transport not in TRANSPORTS:
            raise ValidationError(f"OA/ERP 连接方式只能是 {'、'.join(TRANSPORTS)}")


def upsert_connector(session: Session, source_id: str, *, kind: str, config: dict) -> dict:
    row = _source(session, source_id, role="admin")
    if kind not in CONNECTOR_KINDS:
        raise ValidationError(f"连接器类型只能是 {'、'.join(CONNECTOR_KINDS)}")
    _validate_connector_config(kind, config)
    connector = _connector(session, source_id)
    if connector is None:
        connector = DataSourceConnector(
            id=new_id("cnc"),
            tenant_id=row.tenant_id,
            source_id=source_id,
            kind=kind,
            config=_dump(config),
        )
        session.add(connector)
    else:
        connector.kind = kind
        connector.config = _dump(config)
    session.flush()
    _audit(
        session,
        "datasource.connector.save",
        target=row.name,
        detail={"source_id": source_id, "kind": kind},
    )
    return source_row(session, row)


def test_connector(session: Session, source_id: str) -> dict:
    row = _source(session, source_id, role="admin")
    connector = _connector(session, source_id)
    if connector is None:
        raise NotFound("该数据源还没有连接配置")
    config = _load(connector.config, {})
    ok = False
    detail = ""
    category = "config"
    try:
        if connector.kind == "db":
            ok, detail, category = _test_db(config)
        elif connector.kind == "file":
            root = Path(str(config.get("root") or "")).expanduser()
            if not root.exists() or not root.is_dir():
                detail = f"目录不存在或不是目录：{root}"
                category = "connect"
            else:
                ok = True
                detail = f"目录可读：{root}"
                category = "connect"
        elif connector.kind == "object":
            try:
                import boto3  # type: ignore  # noqa: F401

                detail = "boto3 已安装，但未配置凭据与端点，未在真实对象存储上验证"
            except ModuleNotFoundError:
                detail = "对象存储驱动未安装（boto3），未在真实 S3 上验证"
            category = "driver"
        elif connector.kind == "oa":
            detail = "配置完整；缺少客户系统访问凭据，未在真实 OA/ERP 上联调"
            category = "credential"
        else:
            detail = "该类型为推送式接入，无需主动连接测试"
            category = "config"
    except Exception as exc:  # noqa: BLE001 - 连接失败要如实回报分类
        ok, detail = False, f"连接失败：{exc}"
        category = "connect"

    connector.last_test_at = _now()
    connector.last_test_ok = ok
    connector.last_test_detail = detail[:300]
    _touch_health(session, row, ok=ok, error="" if ok else detail)
    session.flush()
    _audit(
        session,
        "datasource.connector.test",
        target=row.name,
        detail={"source_id": source_id, "kind": connector.kind, "ok": ok, "category": category},
        status="ok" if ok else "failed",
    )
    return {
        "source_id": source_id,
        "kind": connector.kind,
        "ok": ok,
        "category": category,
        "detail": detail,
        "tested_at": connector.last_test_at.isoformat(),
        "verified_in_real_env": bool(ok and connector.kind in {"db", "file"}),
    }


def _test_db(config: dict) -> tuple[bool, str, str]:
    dsn = str(config.get("dsn") or "").strip()
    target = str(config.get("target") or "").strip()
    if not OBJECT_KEY_RE.match(target):
        raise ValidationError("target 必须是合法的表名或视图名")
    try:
        from sqlalchemy import create_engine
    except ModuleNotFoundError:  # pragma: no cover - SQLAlchemy 是必装依赖
        return False, "SQLAlchemy 未安装", "driver"
    try:
        engine = create_engine(dsn, pool_pre_ping=False)
        with engine.connect() as connection:
            connection.execute(sql_text(f"SELECT 1 FROM {target} LIMIT 1"))
        return True, f"连接成功，可读取 {target}", "connect"
    except ModuleNotFoundError as exc:
        return False, f"数据库驱动未安装：{exc.name or exc}", "driver"
    except Exception as exc:  # noqa: BLE001
        return False, f"连接失败：{exc}", "connect"


# ---------------------------------------------------------------- FR-DS-003

def _root_of(session: Session, source: DataSource) -> Path:
    config = _effective_config(source, _connector(session, source.id))
    raw = str(config.get("root") or "").strip()
    if not raw:
        raise ValidationError("该数据源没有配置 root 目录")
    root = Path(raw).expanduser()
    if not root.exists() or not root.is_dir():
        raise ValidationError(f"目录不存在或不可读：{root}")
    return root.resolve()


def _scan_files(root: Path, *, pattern: str = "*") -> list[dict]:
    entries: list[dict] = []
    for path in sorted(root.rglob(pattern)):
        if not path.is_file():
            continue
        stat = path.stat()
        rel = path.relative_to(root).as_posix()
        entries.append(
            {
                "path": rel,
                "name": path.name,
                "size_bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
                "fingerprint": f"{stat.st_size}:{int(stat.st_mtime)}",
            }
        )
        if len(entries) >= MAX_BROWSE_ENTRIES:
            break
    return entries


def _upsert_snapshot(session: Session, source: DataSource, entry: dict) -> None:
    row = session.scalars(
        select(SourceSnapshot).where(
            SourceSnapshot.tenant_id == source.tenant_id,
            SourceSnapshot.source_id == source.id,
            SourceSnapshot.path == entry["path"],
        )
    ).first()
    if row is None:
        row = SourceSnapshot(
            id=new_id("snp"),
            tenant_id=source.tenant_id,
            source_id=source.id,
            path=entry["path"],
        )
        session.add(row)
    row.name = entry["name"][:240]
    row.size_bytes = int(entry["size_bytes"])
    row.modified_at = entry["modified_at"]
    row.fingerprint = entry["fingerprint"]


def browse_source(session: Session, source_id: str, *, path: str = "") -> dict:
    row = _source(session, source_id, role="member")
    if row.kind not in {"file", "object"}:
        raise ValidationError("只有文件系统或对象存储数据源支持浏览")
    if row.kind == "object":
        _audit(session, "datasource.browse", target=row.name, detail={"source_id": source_id, "supported": False})
        return {
            "source_id": source_id,
            "supported": False,
            "reason": "对象存储浏览需要 boto3 与访问凭据，本机未安装/未配置，未在真实对象存储上验证",
            "entries": [],
        }

    root = _root_of(session, row)
    target = (root / path).resolve() if path else root
    if root not in target.parents and target != root:
        raise ValidationError("浏览路径越出数据源根目录")
    if not target.exists() or not target.is_dir():
        raise ValidationError(f"目录不存在：{target}")

    pattern = str(_effective_config(row, _connector(session, source_id)).get("pattern") or "*")
    entries = _scan_files(target, pattern=pattern)
    for entry in entries:
        entry["path"] = ((Path(path) / entry["path"]).as_posix() if path else entry["path"])
        entry["modified_at"] = entry["modified_at"].isoformat()
        _upsert_snapshot(
            session,
            row,
            {
                "path": entry["path"],
                "name": entry["name"],
                "size_bytes": entry["size_bytes"],
                "modified_at": datetime.fromisoformat(entry["modified_at"]),
                "fingerprint": entry["fingerprint"],
            },
        )
    session.flush()
    _audit(
        session,
        "datasource.browse",
        target=row.name,
        detail={"source_id": source_id, "path": path or "/", "entries": len(entries)},
    )
    return {"source_id": source_id, "supported": True, "root": str(root), "entries": entries}


# ---------------------------------------------------------------- FR-DS-004

def list_connector_kinds(session: Session) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(ConnectorKind)
        .where(ConnectorKind.tenant_id == context.tenant_id)
        .order_by(ConnectorKind.created_at.asc())
    ).all()
    if not rows:
        _seed_connector_kinds(session)
        rows = session.scalars(
            select(ConnectorKind)
            .where(ConnectorKind.tenant_id == context.tenant_id)
            .order_by(ConnectorKind.created_at.asc())
        ).all()
    return [
        {
            "id": row.id,
            "kind": row.kind,
            "label": row.label,
            "transport": row.transport,
            "status": row.status,
            "note": row.note,
        }
        for row in rows
    ]


def _seed_connector_kinds(session: Session) -> None:
    context = require(session)
    seeds = [
        ("db", "关系型数据库", "sql", "按表或视图接入，支持字段选择、过滤条件与增量标识"),
        ("file", "文件系统", "file", "本地目录与网络文件系统，保留目录层级"),
        ("object", "对象存储", "s3", "兼容 S3 的对象存储，按前缀批量接入"),
        ("oa", "OA / ERP 业务系统", "rest", "接口、事件或数据库视图三种接入方式"),
        ("api", "API / Webhook", "rest", "REST 推送与 Webhook 事件，含签名与限流"),
        ("web", "网页与公开信息", "file", "域名白名单内按深度采集公开页面"),
    ]
    for kind, label, transport, note in seeds:
        session.add(
            ConnectorKind(
                id=new_id("cnk"),
                tenant_id=context.tenant_id,
                kind=kind,
                label=label,
                transport=transport,
                status="active",
                note=note,
            )
        )
    session.flush()


def register_connector_kind(
    session: Session,
    *,
    kind: str,
    label: str = "",
    transport: str = "rest",
    note: str = "",
) -> dict:
    require_role(session, "admin")
    context = require(session)
    target = str(kind or "").strip().lower()
    if not OBJECT_KEY_RE.match(target):
        raise ValidationError("连接器标识必须是字母开头的字母数字下划线组合")
    if transport not in TRANSPORTS:
        raise ValidationError(f"接入方式只能是 {'、'.join(TRANSPORTS)}")
    row = session.scalars(
        select(ConnectorKind).where(ConnectorKind.tenant_id == context.tenant_id, ConnectorKind.kind == target)
    ).first()
    if row is None:
        row = ConnectorKind(id=new_id("cnk"), tenant_id=context.tenant_id, kind=target)
        session.add(row)
    row.label = (label or target)[:80]
    row.transport = transport
    row.note = note[:200]
    session.flush()
    _audit(session, "connector.register", target=target, detail={"kind": target, "transport": transport})
    return {"id": row.id, "kind": row.kind, "label": row.label, "transport": row.transport, "note": row.note}


# ---------------------------------------------------------------- FR-DS-005

def create_inbound(
    session: Session,
    source_id: str,
    *,
    field_map: dict | None = None,
    rate_limit_per_min: int = 60,
) -> dict:
    row = _source(session, source_id, role="admin")
    if row.kind not in {"api", "oa"}:
        raise ValidationError("只有 API 或 OA/ERP 类型的数据源支持 Webhook 接入")
    if rate_limit_per_min <= 0 or rate_limit_per_min > 6000:
        raise ValidationError("每分钟接收上限需在 1..6000 之间")
    mapping = field_map or {"title": "title", "content": "content"}
    if not isinstance(mapping, dict) or "content" not in mapping:
        raise ValidationError("字段映射必须包含 content")

    endpoint = InboundEndpoint(
        id=new_id("inb"),
        tenant_id=row.tenant_id,
        source_id=source_id,
        token="inb_" + secrets.token_hex(16),
        secret=secrets.token_hex(24),
        rate_limit_per_min=int(rate_limit_per_min),
        field_map=_dump(mapping),
        status="active",
    )
    session.add(endpoint)
    session.flush()
    _audit(
        session,
        "datasource.inbound.create",
        target=row.name,
        detail={"source_id": source_id, "endpoint_id": endpoint.id},
    )
    return {
        "id": endpoint.id,
        "source_id": source_id,
        "token": endpoint.token,
        # 密钥只在创建时返回一次，列表接口不再回显
        "secret": endpoint.secret,
        "field_map": mapping,
        "rate_limit_per_min": endpoint.rate_limit_per_min,
        "status": endpoint.status,
    }


def list_inbound(session: Session, source_id: str) -> list[dict]:
    row = _source(session, source_id, role="admin")
    rows = session.scalars(
        select(InboundEndpoint).where(
            InboundEndpoint.tenant_id == row.tenant_id,
            InboundEndpoint.source_id == source_id,
        )
    ).all()
    return [
        {
            "id": item.id,
            "token": item.token,
            "field_map": _load(item.field_map, {}),
            "rate_limit_per_min": item.rate_limit_per_min,
            "status": item.status,
        }
        for item in rows
    ]


def _resolve_field(payload: Any, path: str) -> str:
    current: Any = payload
    for part in str(path or "").split("."):
        if not part:
            continue
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return ""
    return "" if current is None else str(current)


INBOUND_DEDUPE_MINUTES = 30


def _find_duplicate_inbound(
    session: Session, endpoint: InboundEndpoint, idem_key: str, digest: str
) -> SyncJob | None:
    """找这次推送是否已经收过：显式幂等键不限时间，内容指纹只在时间窗内。"""

    statement = select(SyncJob).where(
        SyncJob.tenant_id == endpoint.tenant_id,
        SyncJob.source_id == endpoint.source_id,
        SyncJob.mode == "inbound",
    )
    if idem_key:
        statement = statement.where(SyncJob.idem_key == idem_key)
    else:
        # 同一个内容指纹不设时间窗会把「每月合法推送同一份报表」永久吞掉，
        # 30 分钟只覆盖「超时重试/网关重发」这一种真实场景。
        statement = statement.where(
            SyncJob.content_sha256 == digest,
            SyncJob.created_at >= _now() - timedelta(minutes=INBOUND_DEDUPE_MINUTES),
        )
    return session.scalars(statement.order_by(SyncJob.created_at.desc()).limit(1)).first()


def receive_inbound(
    session: Session,
    token: str,
    *,
    body: bytes,
    signature: str,
    idem_key: str = "",
) -> dict:
    # 接入点令牌全局唯一、调用方还没有登录态：这一步必须显式跨租户，
    # 否则行级安全会把「按 token 找接入点」挡成 404。
    with system_scope(session, "inbound_token"):
        # tenant-scoped-by: Webhook 接入点按全局 token 定位（token 即凭据，调用方没有登录态）；
        # 后续所有读写都在 bound() 到该接入点所属租户的作用域内完成。
        endpoint = session.scalars(select(InboundEndpoint).where(InboundEndpoint.token == token)).first()
    if endpoint is None:
        raise NotFound("接入点不存在")
    if endpoint.status != "active":
        raise Conflict("接入点已停用")

    # 限流走数据库计数，跨进程也成立（进程内计数在多 worker 下会失真）
    since = _now() - timedelta(minutes=1)
    with bound(session, TenantContext(tenant_id=endpoint.tenant_id, role="admin")):
        recent = session.scalar(
            select(func.count())
            .select_from(SyncJob)
            .where(
                SyncJob.tenant_id == endpoint.tenant_id,
                SyncJob.source_id == endpoint.source_id,
                SyncJob.mode == "inbound",
                SyncJob.created_at >= since,
            )
        )
    if int(recent or 0) >= endpoint.rate_limit_per_min:
        raise QuotaExceeded("超过每分钟接收上限，请稍后重试")

    expected = hmac.new(endpoint.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    provided = (signature or "").strip().lower()
    if not provided or not hmac.compare_digest(expected, provided):
        raise Unauthorized("签名校验失败")

    try:
        payload = json.loads(body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationError(f"请求体不是合法 JSON：{exc}") from exc

    mapping = _load(endpoint.field_map, {"title": "title", "content": "content"})
    content = _resolve_field(payload, mapping.get("content", "content"))
    if not content.strip():
        raise ValidationError("映射后的 content 为空")
    title = _resolve_field(payload, mapping.get("title", "title")) or "Webhook 数据"

    # 幂等：Webhook 的调用方一旦超时就会重试，而「收到两次」在业务上通常
    # 只该产生一篇文档。显式 Idempotency-Key 无限期生效（调用方自己声明是同一次），
    # 没给键时退化为「同一内容在时间窗内重发只算一次」。
    digest = hashlib.sha256(body).hexdigest()
    with bound(session, TenantContext(tenant_id=endpoint.tenant_id, role="admin")):
        prior = _find_duplicate_inbound(session, endpoint, idem_key.strip()[:120], digest)
    if prior is not None and prior.status != "failed":
        return {
            "accepted": True,
            "duplicate": True,
            "document_id": prior.document_id,
            "job_id": prior.id,
            "status": prior.status,
        }

    with bound(session, TenantContext(tenant_id=endpoint.tenant_id, role="admin")):
        source = session.get(DataSource, endpoint.source_id)
    if source is None:
        raise NotFound("接入点对应的数据源已不存在")

    # Webhook 没有登录态：按接入点所属租户显式绑定上下文，否则仓储与审计会拒绝执行
    context = TenantContext(
        tenant_id=endpoint.tenant_id,
        user_id=source.created_by or f"inbound:{endpoint.id[-6:]}",
        role="admin",
    )
    with bound(session, context):
        job = SyncJob(
            id=new_id("sjb"),
            tenant_id=endpoint.tenant_id,
            source_id=endpoint.source_id,
            mode="inbound",
            status="running",
            total=1,
            idem_key=idem_key.strip()[:120],
            content_sha256=digest,
        )
        session.add(job)
        session.flush()

        try:
            # 请求里只做校验、解析与落库（毫秒级）。嵌入交给后台索引：
            # 上游一批 10 条、约 11 块/秒，Webhook 若同步等嵌入，一篇大文档
            # 就会把推送卡到分钟级，调用方超时重试再叠加出重复数据。
            document = _ingest(
                session,
                source,
                f"webhook/{title[:60]}.txt",
                content.encode("utf-8"),
                title=title,
                defer_embedding=True,
            )
            job.succeeded = 1
            job.status = "succeeded"
            job.document_id = document.id
            job.note = "向量索引在后台补齐" if document.status == "indexing" else ""
            _record_lineage(session, source, document, f"inbound/{endpoint.id[-8:]}", ["title", "content"])
            result = {
                "accepted": True,
                "duplicate": False,
                "document_id": document.id,
                "job_id": job.id,
                "status": document.status,
            }
        except Exception as exc:  # noqa: BLE001 - 接收失败要落死信而不是 500
            job.failed = 1
            job.status = "failed"
            job.note = str(exc)[:300]
            session.add(
                SyncDeadLetter(
                    id=new_id("dlq"),
                    tenant_id=endpoint.tenant_id,
                    source_id=endpoint.source_id,
                    object_key=f"inbound/{endpoint.id[-8:]}",
                    payload=_dead_payload(f"webhook-{endpoint.id[-6:]}.txt", content.encode("utf-8")),
                    error=str(exc)[:400],
                    attempts=1,
                    status="open",
                )
            )
            result = {"accepted": False, "error": str(exc), "job_id": job.id}
        job.finished_at = _now()
        session.flush()
        _audit(
            session,
            "datasource.webhook.receive",
            target=title[:80],
            detail={"source_id": endpoint.source_id, "ok": result["accepted"]},
            status="ok" if result["accepted"] else "failed",
        )
    return result


# ---------------------------------------------------------------- FR-DS-006

def _fetch(url: str) -> tuple[int, str]:
    if _FETCHER is not None:
        return _FETCHER(url)
    import httpx

    response = httpx.get(url, timeout=10, follow_redirects=True)
    return response.status_code, response.text


def start_crawl(session: Session, source_id: str, *, url: str, depth: int = 1) -> dict:
    row = _source(session, source_id, role="admin")
    if row.kind != "web":
        raise ValidationError("只有网页类型的数据源支持采集")
    if depth < 1 or depth > 3:
        raise ValidationError("采集深度需在 1..3 之间")
    config = _effective_config(row, _connector(session, source_id))
    domains = [str(item).lower() for item in (config.get("domains") or [])]
    if not domains:
        raise ValidationError("网页数据源必须配置域名白名单 domains")
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValidationError("采集地址必须是 http 或 https")
    host = (parsed.hostname or "").lower()
    if host not in domains:
        raise ValidationError(f"域名 {host or '未知'} 不在白名单内")

    job = CrawlJob(id=new_id("crw"), tenant_id=row.tenant_id, source_id=source_id, url=url, status="running")
    session.add(job)
    session.commit()

    pages = 0
    error = ""
    try:
        status_code, html = _fetch(url)
        if status_code >= 400:
            raise ValueError(f"抓取失败：HTTP {status_code}")
        pages += 1
        title = _html_title(html) or host
        document = _ingest(session, row, f"web/{host}/{abs(hash(url)) % 10**8}.html", html.encode("utf-8"), title=title)
        _record_lineage(session, row, document, url, ["url", "html"])
        links = _same_host_links(html, host, limit=MAX_CRAWL_PAGES)[: MAX_CRAWL_PAGES * max(depth - 1, 0)]
        for link in links:
            try:
                code, page_html = _fetch(link)
                if code >= 400:
                    continue
                page_title = _html_title(page_html) or link
                page_doc = _ingest(
                    session,
                    row,
                    f"web/{host}/{abs(hash(link)) % 10**8}.html",
                    page_html.encode("utf-8"),
                    title=page_title,
                )
                _record_lineage(session, row, page_doc, link, ["url", "html"])
                pages += 1
            except Exception as exc:  # noqa: BLE001 - 单页失败不影响整次采集
                session.add(
                    SyncDeadLetter(
                        id=new_id("dlq"),
                        tenant_id=row.tenant_id,
                        source_id=source_id,
                        object_key=link,
                        payload=_dump({"url": link}),
                        error=str(exc)[:400],
                        attempts=1,
                        status="open",
                    )
                )
        job.status = "succeeded"
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        error = str(exc)[:300]
    job.pages = pages
    job.error = error
    session.flush()
    _touch_health(session, row, ok=job.status == "succeeded", error=error)
    _audit(
        session,
        "datasource.crawl.run",
        target=url[:120],
        detail={"source_id": source_id, "pages": pages, "ok": job.status == "succeeded"},
        status="ok" if job.status == "succeeded" else "failed",
    )
    return {"job_id": job.id, "status": job.status, "pages": pages, "error": error}


def _html_title(html: str) -> str:
    import re as _re

    match = _re.search(r"<title[^>]*>(.*?)</title>", html, flags=_re.S | _re.I)
    return match.group(1).strip()[:200] if match else ""


def _same_host_links(html: str, host: str, *, limit: int) -> list[str]:
    import re as _re
    from urllib.parse import urljoin, urlparse

    found: list[str] = []
    for match in _re.finditer(r'href="([^"#]+)"', html, flags=_re.I):
        candidate = match.group(1).strip()
        if not candidate.startswith(("http://", "https://")):
            continue
        if (urlparse(candidate).hostname or "").lower() != host:
            continue
        if candidate not in found:
            found.append(urljoin(candidate, ""))
        if len(found) >= limit:
            break
    return found


# ---------------------------------------------------------------- FR-DS-007

def _dead_payload(filename: str, data: bytes) -> str:
    if len(data) > MAX_DEAD_PAYLOAD:
        return _dump({"filename": filename, "truncated": True, "size": len(data)})
    return _dump({"filename": filename, "b64": base64.b64encode(data).decode("ascii")})


def _record_lineage(session: Session, source: DataSource, document: Document, object_key: str, fields: list[str]) -> None:
    session.add(
        SourceLineage(
            id=new_id("lin"),
            tenant_id=source.tenant_id,
            source_id=source.id,
            document_id=document.id,
            object_key=object_key[:300],
            fields=_dump([{"field": name} for name in fields]),
        )
    )
    _apply_classification(session, source, document)


def _apply_classification(session: Session, source: DataSource, document: Document) -> None:
    """把数据源与 ACL 的最高密级写到文档元数据，保证权限沿数据源继承。"""

    level = _effective_level(session, source)
    row = session.scalars(
        select(DocMetadata).where(
            DocMetadata.tenant_id == source.tenant_id,
            DocMetadata.document_id == document.id,
        )
    ).first()
    if row is None:
        row = DocMetadata(id=new_id("dmd"), tenant_id=source.tenant_id, document_id=document.id)
        session.add(row)
    row.classification = level


def _ingest(
    session: Session,
    source: DataSource,
    filename: str,
    data: bytes,
    *,
    title: str = "",
    defer_embedding: bool = False,
) -> Document:
    if _INGEST_HOOK is not None:
        _INGEST_HOOK(filename)
    if len(data) > MAX_INGEST_BYTES:
        raise ValidationError(f"单个对象超过 {MAX_INGEST_BYTES // (1024 * 1024)}MB 上限：{filename}")
    return knowledge.ingest_file(
        session,
        filename=filename,
        data=data,
        title=title or filename,
        visibility="tenant",
        defer_embedding=defer_embedding,
    )


def _touch_health(session: Session, source: DataSource, *, ok: bool, error: str = "") -> SourceHealth:
    row = _health(session, source.id)
    if row is None:
        row = SourceHealth(id=new_id("hlh"), tenant_id=source.tenant_id, source_id=source.id)
        session.add(row)
    if ok:
        row.status = "healthy"
        row.last_success_at = _now()
        row.last_error = ""
        row.failure_streak = 0
    else:
        streak = int(row.failure_streak or 0)
        row.status = "degraded" if streak < 3 else "down"
        row.last_error = (error or "同步失败")[:300]
        row.failure_streak = streak + 1
    return row


def start_sync(session: Session, source_id: str, *, mode: str = "full") -> dict:
    row = _source(session, source_id, role="admin")
    target_mode = str(mode or "full").strip().lower()
    if target_mode not in JOB_MODES:
        raise ValidationError("同步模式只能是 full 或 incremental")
    if row.status != "active":
        raise Conflict("数据源已停用或归档，不能发起同步")

    connector = _connector(session, source_id)
    config = _effective_config(row, connector)
    if target_mode == "incremental" and row.kind == "db" and not str(config.get("incremental_key") or "").strip():
        raise ValidationError("增量同步需要配置 incremental_key")

    job = SyncJob(
        id=new_id("sjb"),
        tenant_id=row.tenant_id,
        source_id=source_id,
        mode=target_mode,
        status="running",
        started_at=_now(),
    )
    run = SyncRun(
        id=new_id("srn"),
        tenant_id=row.tenant_id,
        source_id=source_id,
        job_id=job.id,
        mode=target_mode,
        status="running",
        started_at=_now(),
    )
    session.add(job)
    session.add(run)
    # 先提交再干活：SQLite 下长时间读盘期间持有写事务会互相阻塞（编排步骤踩过的坑）
    session.commit()

    total = succeeded = failed = skipped = 0
    note = ""
    try:
        if row.kind == "file":
            total, succeeded, failed, skipped = _sync_files(session, row, config, target_mode)
        elif row.kind == "db":
            total, succeeded, failed, note = _sync_db(session, row, config, target_mode)
        else:
            note = "该类型为推送或抓取式接入：Webhook 走 inbound 接口，网页走 crawl 接口，不做拉取式同步"
        job.status = "succeeded" if failed == 0 else ("partial" if succeeded else "failed")
    except Exception as exc:  # noqa: BLE001 - 同步异常要落终态，不能留在 running
        job.status = "failed"
        note = str(exc)[:300]

    job.total = total
    job.succeeded = succeeded
    job.failed = failed
    job.note = note[:300]
    job.finished_at = _now()
    run.status = job.status
    run.objects = total
    run.documents = succeeded
    run.error = note[:300]
    run.finished_at = _now()
    if job.status in {"succeeded", "partial"}:
        row.last_synced_at = _now()
        row.last_cursor = f"{target_mode}:{job.id}"
    session.flush()
    _touch_health(session, row, ok=job.status in {"succeeded", "partial"}, error=note)
    _audit(
        session,
        "datasource.sync.run",
        target=row.name,
        detail={
            "source_id": source_id,
            "job_id": job.id,
            "mode": target_mode,
            "total": total,
            "succeeded": succeeded,
            "failed": failed,
            "skipped": skipped,
        },
        status="ok" if job.status in {"succeeded", "partial"} else "failed",
    )
    return {
        "job_id": job.id,
        "run_id": run.id,
        "mode": target_mode,
        "status": job.status,
        "total": total,
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "note": note,
    }


def _sync_files(session: Session, source: DataSource, config: dict, mode: str) -> tuple[int, int, int, int]:
    root = _root_of(session, source)
    pattern = str(config.get("pattern") or "*")
    entries = _scan_files(root, pattern=pattern)
    succeeded = failed = skipped = 0

    snapshots = {
        row.path: row.fingerprint
        for row in session.scalars(
            select(SourceSnapshot).where(
                SourceSnapshot.tenant_id == source.tenant_id,
                SourceSnapshot.source_id == source.id,
            )
        ).all()
    }

    for entry in entries:
        if mode == "incremental" and snapshots.get(entry["path"]) == entry["fingerprint"]:
            skipped += 1
            continue
        path = root / entry["path"]
        try:
            data = path.read_bytes()
            document = _ingest(session, source, entry["path"], data, title=entry["path"])
            _record_lineage(
                session,
                source,
                document,
                entry["path"],
                ["path", "size_bytes", "modified_at"],
            )
            _upsert_snapshot(session, source, entry)
            succeeded += 1
        except Exception as exc:  # noqa: BLE001 - 单文件失败进死信，不中断整次同步
            failed += 1
            try:
                payload_data = path.read_bytes()
            except OSError:
                payload_data = b""
            session.add(
                SyncDeadLetter(
                    id=new_id("dlq"),
                    tenant_id=source.tenant_id,
                    source_id=source.id,
                    object_key=entry["path"][:300],
                    payload=_dead_payload(entry["path"], payload_data),
                    error=str(exc)[:400],
                    attempts=1,
                    status="open",
                )
            )
        session.flush()
    return len(entries), succeeded, failed, skipped


def _sync_db(session: Session, source: DataSource, config: dict, mode: str) -> tuple[int, int, int, str]:
    dsn = str(config.get("dsn") or "").strip()
    target = str(config.get("target") or "").strip()
    if not OBJECT_KEY_RE.match(target):
        raise ValidationError("target 必须是合法的表名或视图名")
    fields = [str(name) for name in (config.get("fields") or []) if OBJECT_KEY_RE.match(str(name))]
    columns = ", ".join(fields) if fields else "*"
    where = ""
    params: dict = {}
    if mode == "incremental":
        key = str(config.get("incremental_key") or "").strip()
        if not OBJECT_KEY_RE.match(key):
            raise ValidationError("incremental_key 必须是合法列名")
        cursor = source.last_cursor.split("|", 1)[1] if "|" in source.last_cursor else ""
        if cursor:
            where = f" WHERE {key} > :cursor"
            params["cursor"] = cursor

    from sqlalchemy import create_engine

    engine = create_engine(dsn)
    with engine.connect() as connection:
        result = connection.execute(sql_text(f"SELECT {columns} FROM {target}{where} LIMIT 200"), params)
        rows = result.mappings().all()

    if not rows:
        return 0, 0, 0, "查询无新增数据"

    lines = ["\t".join(str(key) for key in rows[0].keys())]
    lines += ["\t".join("" if value is None else str(value) for value in row.values()) for row in rows]
    text_body = "\n".join(lines).encode("utf-8")
    document = _ingest(session, source, f"db/{target}.tsv", text_body, title=f"{target} 同步数据")
    _record_lineage(session, source, document, f"db/{target}", list(rows[0].keys()))
    if mode == "incremental":
        key = str(config.get("incremental_key") or "")
        last = rows[-1].get(key)
        if last is not None:
            source.last_cursor = f"{key}|{last}"
    return len(rows), 1, 0, ""


# ---------------------------------------------------------------- FR-DS-008

def upsert_acl(
    session: Session,
    source_id: str,
    *,
    subject_type: str = "department",
    subject: str,
    classification: str,
    permission: str = "read",
) -> dict:
    row = _source(session, source_id, role="admin")
    if subject_type not in {"department", "role", "user"}:
        raise ValidationError("主体类型只能是 department、role 或 user")
    if not str(subject or "").strip():
        raise ValidationError("主体不能为空")
    if permission not in {"read", "write", "none"}:
        raise ValidationError("权限只能是 read、write 或 none")
    level = _level(classification, field="分类等级")
    if LEVEL_ORDER[level] < LEVEL_ORDER[row.data_level]:
        # BR-003：沿数据源逐级继承，只能上调
        raise ValidationError("分类等级不能低于数据源本身的数据等级")

    existing = session.scalars(
        select(SourceAclMapping).where(
            SourceAclMapping.tenant_id == row.tenant_id,
            SourceAclMapping.source_id == source_id,
            SourceAclMapping.subject == str(subject).strip(),
        )
    ).first()
    if existing is None:
        existing = SourceAclMapping(
            id=new_id("acl"),
            tenant_id=row.tenant_id,
            source_id=source_id,
            subject=str(subject).strip()[:80],
        )
        session.add(existing)
    existing.subject_type = subject_type
    existing.classification = level
    existing.permission = permission
    session.flush()
    _audit(
        session,
        "datasource.acl.update",
        target=row.name,
        detail={"source_id": source_id, "subject": existing.subject, "classification": level},
    )
    return {
        "id": existing.id,
        "source_id": source_id,
        "subject_type": existing.subject_type,
        "subject": existing.subject,
        "classification": existing.classification,
        "permission": existing.permission,
    }


def list_acl(session: Session, source_id: str) -> list[dict]:
    row = _source(session, source_id, role="member")
    rows = session.scalars(
        select(SourceAclMapping).where(
            SourceAclMapping.tenant_id == row.tenant_id,
            SourceAclMapping.source_id == source_id,
        )
    ).all()
    return [
        {
            "id": item.id,
            "subject_type": item.subject_type,
            "subject": item.subject,
            "classification": item.classification,
            "permission": item.permission,
        }
        for item in rows
    ]


def _effective_level(session: Session, source: DataSource) -> str:
    rows = session.scalars(
        select(SourceAclMapping).where(
            SourceAclMapping.tenant_id == source.tenant_id,
            SourceAclMapping.source_id == source.id,
        )
    ).all()
    level = source.data_level
    for item in rows:
        if LEVEL_ORDER.get(item.classification, 0) > LEVEL_ORDER.get(level, 0):
            level = item.classification
    return level


# ---------------------------------------------------------------- FR-DS-009

def list_dead_letters(session: Session, *, status: str = "") -> list[dict]:
    require_role(session, "admin")
    context = require(session)
    stmt = select(SyncDeadLetter).where(SyncDeadLetter.tenant_id == context.tenant_id)
    if status:
        stmt = stmt.where(SyncDeadLetter.status == status)
    rows = session.scalars(stmt.order_by(SyncDeadLetter.created_at.desc())).all()
    return [
        {
            "id": row.id,
            "source_id": row.source_id,
            "object_key": row.object_key,
            "error": row.error,
            "attempts": row.attempts,
            "status": row.status,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]


def replay_dead_letter(session: Session, letter_id: str) -> dict:
    require_role(session, "admin")
    context = require(session)
    row = session.scalars(
        select(SyncDeadLetter).where(
            SyncDeadLetter.tenant_id == context.tenant_id,
            SyncDeadLetter.id == letter_id,
        )
    ).first()
    if row is None:
        raise NotFound("死信不存在")
    if row.status == "replayed":
        raise Conflict("该死信已成功重放，无需重复提交")

    source = session.get(DataSource, row.source_id)
    if source is None:
        raise NotFound("死信对应的数据源已不存在")
    payload = _load(row.payload, {})
    if payload.get("truncated") or "b64" not in payload:
        raise ValidationError("该死信的原始内容未保留（超过 200KB 或为外部对象），请重新同步")

    data = base64.b64decode(payload["b64"])
    filename = str(payload.get("filename") or row.object_key or "replay.bin")
    row.attempts = int(row.attempts or 0) + 1
    try:
        document = _ingest(session, source, filename, data, title=filename)
        _record_lineage(session, source, document, row.object_key or filename, ["path", "replay"])
        row.status = "replayed"
        result = {"ok": True, "document_id": document.id, "attempts": row.attempts}
        _touch_health(session, source, ok=True)
    except Exception as exc:  # noqa: BLE001
        row.error = str(exc)[:400]
        result = {"ok": False, "error": str(exc), "attempts": row.attempts}
        _touch_health(session, source, ok=False, error=str(exc))
    session.flush()
    _audit(
        session,
        "datasource.deadletter.replay",
        target=row.object_key[:120],
        detail={"letter_id": row.id, "ok": result["ok"], "attempts": row.attempts},
        status="ok" if result["ok"] else "failed",
    )
    return {**result, "letter_id": row.id, "status": row.status}


# ---------------------------------------------------------------- FR-DS-010

def check_health(session: Session, source_id: str) -> dict:
    row = _source(session, source_id, role="member")
    open_letters = session.scalar(
        select(func.count())
        .select_from(SyncDeadLetter)
        .where(
            SyncDeadLetter.tenant_id == row.tenant_id,
            SyncDeadLetter.source_id == source_id,
            SyncDeadLetter.status == "open",
        )
    )
    last_job = session.scalars(
        select(SyncJob)
        .where(SyncJob.tenant_id == row.tenant_id, SyncJob.source_id == source_id)
        .order_by(SyncJob.created_at.desc())
    ).first()

    if row.status == "disabled":
        status = "disabled"
    elif row.status == "archived":
        status = "archived"
    elif last_job is None:
        status = "unknown"
    elif last_job.status == "failed" or int(open_letters or 0) > 0:
        status = "degraded"
    else:
        status = "healthy"

    health = _health(session, source_id)
    if health is None:
        health = SourceHealth(id=new_id("hlh"), tenant_id=row.tenant_id, source_id=source_id)
        session.add(health)
    health.status = status
    if status == "healthy":
        health.last_success_at = _now()
        health.last_error = ""
        health.failure_streak = 0
    session.flush()
    _audit(
        session,
        "datasource.health.check",
        target=row.name,
        detail={"source_id": source_id, "status": status, "open_dead_letters": int(open_letters or 0)},
    )
    return {
        "source_id": source_id,
        "status": status,
        "open_dead_letters": int(open_letters or 0),
        "last_job": (
            {
                "job_id": last_job.id,
                "mode": last_job.mode,
                "status": last_job.status,
                "total": last_job.total,
                "succeeded": last_job.succeeded,
                "failed": last_job.failed,
                "finished_at": last_job.finished_at.isoformat() if last_job.finished_at else None,
            }
            if last_job
            else None
        ),
        "last_success_at": health.last_success_at.isoformat() if health.last_success_at else None,
        "last_error": health.last_error,
        "failure_streak": health.failure_streak,
    }


def lineage(session: Session, source_id: str, *, limit: int = 100) -> list[dict]:
    row = _source(session, source_id, role="member")
    rows = session.execute(
        select(SourceLineage, Document.title)
        .join(Document, Document.id == SourceLineage.document_id, isouter=True)
        .where(SourceLineage.tenant_id == row.tenant_id, SourceLineage.source_id == source_id)
        .order_by(SourceLineage.created_at.desc())
        .limit(max(1, min(limit, 500)))
    ).all()
    out = []
    for item, title in rows:
        fields = _load(item.fields, [])
        out.append(
            {
                "document_id": item.document_id,
                "document_title": title or "",
                "object_key": item.object_key,
                "fields": [entry.get("field") for entry in fields if isinstance(entry, dict)],
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
        )
    return out


def document_lineage(session: Session, document_id: str) -> list[dict]:
    require_role(session, "member")
    context = require(session)
    rows = session.scalars(
        select(SourceLineage).where(
            SourceLineage.tenant_id == context.tenant_id,
            SourceLineage.document_id == document_id,
        )
    ).all()
    return [
        {
            "source_id": item.source_id,
            "object_key": item.object_key,
            "fields": [entry.get("field") for entry in _load(item.fields, []) if isinstance(entry, dict)],
        }
        for item in rows
    ]
