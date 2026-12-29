"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.router import api_router
from app.core.config import get_settings
from app.core.errors import (
    AppError,
    DatabaseUnavailable,
    RateLimited,
    sanitized_validation_errors,
)
from app.core.migrations import ensure_schema
from app.core.request_timing import RequestTimingMiddleware

logger = logging.getLogger("ruopu")


def _startup_tasks() -> None:
    """启动期的一次性工作：迁移、RLS 自检、运营员引导、对账、过期清理。

    抽成独立函数是为了让 lifespan 可读，也便于测试单独调用而不必构造整条 lifespan。
    """

    # 在启动时取当前配置，而不是创建 app 时捕获的那份：
    # 测试与部署都可能在建 app 之后才注入环境变量（例如最小权限模式
    # 要求 MIGRATE_ON_STARTUP=0），用旧值会去做角色没有权限的建表。
    current = get_settings()

    # 线程池与连接池成对收敛：同步路由占线程，线程里最长的一步是「等模型/等上游」。
    # 线程数超过连接容量时，多出来的请求会先拿到线程、再在池上排队 30 秒，
    # 最后报 pool timeout——现场看起来像「服务卡死」，实际是配置没对齐。
    try:
        import anyio.to_thread

        anyio.to_thread.current_default_thread_limiter().total_tokens = max(
            4, current.threadpool_size
        )
        logger.info(
            "线程池上限=%s，数据库连接上限=%s（%s + %s 溢出）",
            current.threadpool_size,
            current.db_pool_size + current.db_max_overflow,
            current.db_pool_size,
            current.db_max_overflow,
        )
    except Exception:  # noqa: BLE001
        logger.warning("线程池上限设置失败，沿用默认值", exc_info=True)

    if current.migrate_on_startup:
        ensure_schema()
    else:
        # 最小权限部署：应用角色只有 DML 权限，建表与迁移必须由所有者
        # 在部署步骤里跑（scripts/pg_rls_setup.py --migrate）。
        logger.info("已跳过启动迁移（MIGRATE_ON_STARTUP=0）：迁移应由部署步骤单独执行")

    if current.rls_enabled:
        if current.is_sqlite:
            logger.warning("RLS_ENABLED=1 但当前是 SQLite：行级安全只在 PostgreSQL 上生效，本次不启用")
        else:
            # 超级用户会绕过全部策略，这一行是排障时最先要看的信息。
            # 更进一步：直接查一次角色属性，把「开了但没生效」在启动日志里说死。
            from app.core import db

            try:
                with db.get_engine().connect() as conn:
                    row = conn.execute(
                        text(
                            "select rolsuper, rolbypassrls from pg_roles "
                            "where rolname = current_user"
                        )
                    ).first()
                is_super, bypass = (bool(row[0]), bool(row[1])) if row else (False, False)
            except Exception:  # noqa: BLE001
                is_super, bypass = False, False
                logger.warning("RLS 角色自检失败，无法确认连接角色属性", exc_info=True)
            if is_super or bypass:
                logger.error(
                    "行级安全已开启，但连接角色 %s 具有 %s 属性，会无条件绕过全部策略——"
                    "这层防护当前不生效，请改用 NOSUPERUSER NOBYPASSRLS 的角色",
                    "SUPERUSER" if is_super else "",
                    "BYPASSRLS" if bypass else "",
                )
            else:
                logger.info("行级安全已启用且连接角色无绕过属性：每次事务注入 app.tenant_id")

    # OCR 提供方：按 OCR_PROVIDER 选择。配置写错时不阻止服务启动（OCR 不可用
    # 不该连累其它功能），但必须留下醒目的错误日志，否则会变成「配了却没生效」。
    try:
        from app.services.doc import load_provider_from_env

        logger.info("OCR 提供方=%s", load_provider_from_env().name)
    except Exception:  # noqa: BLE001
        logger.exception("OCR 提供方加载失败，回落 null：扫描件将明确返回 422")

    # 平台运营台是 saas 形态的组件。private 形态没有跨租户运营需求，而它在启动时
    # 会创建一个用户——这会让私有化的「首次初始化」（/auth/bootstrap 要求系统内
    # 零用户）永远返回 403，装完根本进不去。所以按形态跳过，而不是靠部署脚本
    # 「记得别配那两个变量」。
    from app.core import db

    if current.sales_mode == "saas":
        from app.services.platform_ops import ensure_operator

        with db.session_scope() as session:
            result = ensure_operator(session)
        if result.get("created_tenant") or result.get("created_user"):
            # 只记录创建事实，不记录邮箱与口令
            logger.info(
                "平台运营身份已引导创建 tenant=%s user=%s",
                result.get("created_tenant"),
                result.get("created_user"),
            )
    else:
        logger.info("私有化形态：跳过平台运营台身份引导（运营台不在交付范围内）")
    logger.info(
        "Ruopu 启动完成 sales_mode=%s database=%s", current.sales_mode, current.database_url.split("://")[0]
    )

    # 启动对账：把上次进程留下的悬挂回合收敛成可读的失败。
    # 对账失败不应阻止服务启动，但必须留下明确的错误日志。
    try:
        from app.services.reconcile import reconcile_all

        with db.session_scope() as session:
            summary = reconcile_all(session, threshold_seconds=get_settings().turn_stale_seconds)
        if summary["reconciled"]:
            logger.info(
                "启动对账：收敛悬挂回合 %s 个（%s 个租户，补占位消息 %s 条）",
                summary["reconciled"],
                summary["tenants"],
                summary["placeholders"],
            )
    except Exception:  # noqa: BLE001
        logger.exception("启动对账失败，服务继续启动")

    # 沙箱运行记录按保留期清理（FR-DEV-005「测试数据过期清理」）。
    # 沙箱记录含用户提交的代码片段，不该无限期留在库里。
    try:
        from app.services import sandbox as sandbox_service
        from app.core.tenant_context import system_scope

        with db.session_scope() as session:
            # 全局保留期清理：RLS 下必须有跨租户作用域，否则 DELETE 影响 0 行
            with system_scope(session, "sandbox.purge"):
                purged = sandbox_service.purge_expired(session)
        if purged:
            logger.info("已清理 %s 条过期沙箱运行记录", purged)
    except Exception:  # noqa: BLE001
        logger.exception("清理过期沙箱记录失败，服务继续启动")

    # 上次进程被杀时留在 indexing 的文档：不恢复的话它们会永远停在中途，
    # 检索时既没有向量也不报错。
    try:
        from app.services import indexing

        resumed = indexing.resume_pending()
        if resumed:
            logger.info("已重新排队 %s 篇未完成索引的文档", resumed)
    except Exception:  # noqa: BLE001
        logger.exception("恢复未完成索引失败，服务继续启动")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期。

    用 lifespan 而不是 `@app.on_event("startup")`：后者自 FastAPI 0.109 起已标记弃用，
    每次启动都会刷一条 DeprecationWarning，真实告警会被这些噪音盖住。
    """

    _startup_tasks()

    # 定时执行的调度循环：没有它，「定时执行」到点不会自动跑（只有点「立即运行」才会）。
    from app.services import scheduler

    scheduler.start()
    try:
        yield
    finally:
        scheduler.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # 交互式接口文档是给集成方看的，不是给任何能访问入口的人看的。
    # 私有化实例默认关闭（/api/docs、/api/openapi.json、/api/redoc 一并 404），
    # 需要时用 API_DOCS_ENABLED=1 显式打开；saas 形态默认保留。
    docs_url = "/api/docs" if settings.api_docs_enabled else None
    openapi_url = "/api/openapi.json" if settings.api_docs_enabled else None
    redoc_url = "/api/redoc" if settings.api_docs_enabled else None

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=settings.version,
        docs_url=docs_url,
        openapi_url=openapi_url,
        redoc_url=redoc_url,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # 最后添加的中间件最外层：时间戳早于鉴权依赖与路由处理，请求截止时间
    # 因此覆盖会话读取、检索等全部前置等待（复测：chat_sessions 阻塞曾不计入）。
    app.add_middleware(RequestTimingMiddleware)
    app.include_router(api_router)

    @app.exception_handler(AppError)
    def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        headers = None
        if isinstance(exc, RateLimited):
            # 客户端据此等待，而不是立刻重试继续推高锁定计数。
            headers = {"Retry-After": str(exc.retry_after)}
        elif isinstance(exc, DatabaseUnavailable):
            # 数据库短暂不可用：告诉客户端几秒后再试，而不是立刻重试继续撞 503。
            headers = {"Retry-After": str(exc.retry_after)}
        return JSONResponse(exc.to_payload(), status_code=exc.status_code, headers=headers)

    @app.exception_handler(RequestValidationError)
    def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # 统一去掉 input / ctx：422 只用于告诉前端哪个字段错了，不能把请求体
        # 里误传的 secret、api_key 或口令原样回显。
        return JSONResponse(
            {"detail": sanitized_validation_errors(list(exc.errors()))},
            status_code=422,
        )

    @app.get("/")
    def root() -> dict:
        payload = {"app": settings.app_name, "health": "/api/health"}
        if settings.api_docs_enabled:
            payload["docs"] = "/api/docs"
        return payload

    return app


app = create_app()
