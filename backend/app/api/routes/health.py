"""健康检查。"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core import db
from app.core.config import get_settings

router = APIRouter()


@router.get("/health")
def health() -> JSONResponse:
    settings = get_settings()
    db_ok = db.ping()
    payload = {
        "status": "ok" if db_ok else "degraded",
        "app": settings.app_name,
        "version": settings.version,
        "sales_mode": settings.sales_mode,
        "database": {"dialect": db.dialect_name() if db_ok else None, "ok": db_ok},
        "llm_configured": settings.llm_configured,
    }
    return JSONResponse(payload, status_code=200 if db_ok else 503)

