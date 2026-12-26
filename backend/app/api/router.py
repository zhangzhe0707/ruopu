"""API 路由汇总。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    admin,
    admin_dev,
    agents,
    auth,
    billing,
    chat,
    cost,
    datasource,
    doc,
    extensions,
    fde,
    flow,
    gateway,
    governance,
    health,
    internal_turns,
    knowledge,
    meta,
    observability,
    ops,
    orchestration,
    rag,
    runtime,
    workspace,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router, tags=["system"])
api_router.include_router(meta.router, tags=["system"])
api_router.include_router(observability.router, tags=["observability"])
api_router.include_router(auth.router, tags=["auth"])
api_router.include_router(admin.router, tags=["admin"])
api_router.include_router(admin_dev.router, tags=["admin-dev"])
api_router.include_router(agents.router, tags=["agents"])
api_router.include_router(gateway.router, tags=["model"])
api_router.include_router(governance.router, tags=["governance"])
api_router.include_router(internal_turns.router, tags=["internal"])
api_router.include_router(doc.router, tags=["document"])
api_router.include_router(datasource.router, tags=["datasource"])
api_router.include_router(knowledge.router, tags=["knowledge"])
api_router.include_router(extensions.router, tags=["extensions"])
api_router.include_router(fde.router, tags=["fde"])
api_router.include_router(flow.router, tags=["flow"])
api_router.include_router(orchestration.router, tags=["orchestration"])
api_router.include_router(chat.router, tags=["chat"])
api_router.include_router(billing.router, tags=["billing"])
api_router.include_router(cost.router, tags=["cost"])
api_router.include_router(workspace.router, tags=["workspace"])
api_router.include_router(runtime.router, tags=["runtime"])
api_router.include_router(ops.router, tags=["ops"])
api_router.include_router(rag.router, tags=["rag"])
