"""数据源接入能力域路由（FR-DS-001..010）。

路由顺序有讲究：`/data-sources/inbound/{token}` 必须在 `/data-sources/{source_id}` 之前注册，
否则 Webhook 的 token 会被当成数据源 id 吞掉。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import datasource as ds

router = APIRouter()


class SourceIn(BaseModel):
    name: str
    kind: str = "file"
    owner: str = ""
    data_level: str = "internal"
    connect_mode: str = "pull"
    sync_mode: str = "manual"
    auth_basis: str = ""
    config: dict = Field(default_factory=dict)


class SourcePatch(BaseModel):
    name: str | None = None
    owner: str | None = None
    data_level: str | None = None
    sync_mode: str | None = None
    auth_basis: str | None = None
    config: dict | None = None


class StatusIn(BaseModel):
    status: str


class ConnectorIn(BaseModel):
    kind: str
    config: dict = Field(default_factory=dict)


class ConnectorKindIn(BaseModel):
    kind: str
    label: str = ""
    transport: str = "rest"
    note: str = ""


class InboundIn(BaseModel):
    field_map: dict = Field(default_factory=lambda: {"title": "title", "content": "content"})
    rate_limit_per_min: int = 60


class CrawlIn(BaseModel):
    url: str
    depth: int = 1


class SyncIn(BaseModel):
    mode: str = "full"


class AclIn(BaseModel):
    subject_type: str = "department"
    subject: str
    classification: str
    permission: str = "read"


@router.get("/data-sources")
def list_sources(
    keyword: str = Query(default=""),
    status: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    items = ds.list_sources(session, keyword=keyword, status=status)
    return {"items": items, "total": len(items)}


@router.post("/data-sources", status_code=201)
def create_source(
    payload: SourceIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.create_source(
        session,
        name=payload.name,
        kind=payload.kind,
        owner=payload.owner,
        data_level=payload.data_level,
        connect_mode=payload.connect_mode,
        sync_mode=payload.sync_mode,
        auth_basis=payload.auth_basis,
        config=payload.config,
    )
    session.commit()
    return row


@router.get("/connectors")
def list_connector_kinds(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    items = ds.list_connector_kinds(session)
    session.commit()
    return {"items": items, "total": len(items)}


@router.post("/connectors", status_code=201)
def register_connector_kind(
    payload: ConnectorKindIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.register_connector_kind(
        session,
        kind=payload.kind,
        label=payload.label,
        transport=payload.transport,
        note=payload.note,
    )
    session.commit()
    return row


@router.post("/data-sources/inbound/{token}")
async def receive_inbound(
    token: str,
    request: Request,
    session: Session = Depends(db_session),
) -> dict:
    """Webhook 接收：靠 token + HMAC 签名鉴权，不使用租户 JWT。"""

    body = await request.body()
    signature = request.headers.get("x-signature", "")
    # 调用方可带 Idempotency-Key 声明「这是同一次推送」；不带则按内容指纹
    # 在时间窗内去重，避免超时重试重复入库。
    idem_key = request.headers.get("idempotency-key", "")
    result = await _run_blocking(
        ds.receive_inbound, session, token, body=body, signature=signature, idem_key=idem_key
    )
    session.commit()
    return result


async def _run_blocking(func, *args, **kwargs):
    """同步服务放进线程池，避免阻塞事件循环（与项目其它同步路由一致的做法）。"""

    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(func, *args, **kwargs)


@router.get("/data-sources/{source_id}")
def get_source(
    source_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.get_source(session, source_id)
    return row


@router.patch("/data-sources/{source_id}")
def update_source(
    source_id: str,
    payload: SourcePatch,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.update_source(
        session,
        source_id,
        name=payload.name,
        owner=payload.owner,
        data_level=payload.data_level,
        sync_mode=payload.sync_mode,
        auth_basis=payload.auth_basis,
        config=payload.config,
    )
    session.commit()
    return row


@router.post("/data-sources/{source_id}/status")
def set_source_status(
    source_id: str,
    payload: StatusIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.set_status(session, source_id, status=payload.status)
    session.commit()
    return row


@router.put("/data-sources/{source_id}/connector")
def upsert_connector(
    source_id: str,
    payload: ConnectorIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.upsert_connector(session, source_id, kind=payload.kind, config=payload.config)
    session.commit()
    return row


@router.post("/data-sources/{source_id}/test")
def test_connector(
    source_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = ds.test_connector(session, source_id)
    session.commit()
    return result


@router.get("/data-sources/{source_id}/browse")
def browse_source(
    source_id: str,
    path: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = ds.browse_source(session, source_id, path=path)
    session.commit()
    return result


@router.get("/data-sources/{source_id}/inbound")
def list_inbound(
    source_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    items = ds.list_inbound(session, source_id)
    return {"items": items, "total": len(items)}


@router.post("/data-sources/{source_id}/inbound", status_code=201)
def create_inbound(
    source_id: str,
    payload: InboundIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.create_inbound(
        session,
        source_id,
        field_map=payload.field_map,
        rate_limit_per_min=payload.rate_limit_per_min,
    )
    session.commit()
    return row


@router.post("/data-sources/{source_id}/crawl")
def start_crawl(
    source_id: str,
    payload: CrawlIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = ds.start_crawl(session, source_id, url=payload.url, depth=payload.depth)
    session.commit()
    return result


@router.post("/data-sources/{source_id}/sync")
def start_sync(
    source_id: str,
    payload: SyncIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = ds.start_sync(session, source_id, mode=payload.mode)
    session.commit()
    return result


@router.get("/data-sources/{source_id}/acl")
def list_acl(
    source_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    items = ds.list_acl(session, source_id)
    return {"items": items, "total": len(items)}


@router.post("/data-sources/{source_id}/acl")
def upsert_acl(
    source_id: str,
    payload: AclIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = ds.upsert_acl(
        session,
        source_id,
        subject_type=payload.subject_type,
        subject=payload.subject,
        classification=payload.classification,
        permission=payload.permission,
    )
    session.commit()
    return row


@router.get("/sync/dead-letters")
def list_dead_letters(
    status: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    items = ds.list_dead_letters(session, status=status)
    return {"items": items, "total": len(items)}


@router.post("/sync/dead-letters/{letter_id}/replay")
def replay_dead_letter(
    letter_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = ds.replay_dead_letter(session, letter_id)
    session.commit()
    return result


@router.get("/data-sources/{source_id}/health")
def source_health(
    source_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = ds.check_health(session, source_id)
    session.commit()
    return result


@router.get("/data-sources/{source_id}/lineage")
def source_lineage(
    source_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    items = ds.lineage(session, source_id, limit=limit)
    return {"items": items, "total": len(items)}
