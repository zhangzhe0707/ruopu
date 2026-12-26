"""数据库连接：SQLite（开发）与 PostgreSQL（生产）。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import threading

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None

# 行级安全用到的两个事务级 GUC。名字带 app. 前缀，避免与 PostgreSQL 内置参数冲突。
RLS_TENANT_SETTING = "app.tenant_id"
RLS_BYPASS_SETTING = "app.rls_bypass"


def rls_enabled() -> bool:
    """RLS 是否启用。仅 PostgreSQL 有意义；SQLite 下恒为无操作。"""

    try:
        return bool(get_settings().rls_enabled)
    except Exception:  # noqa: BLE001 - 配置读取失败时按关闭处理，不能因此让连接不可用
        return False


def apply_rls_context(session: Session, connection=None) -> None:
    """把会话里的租户与旁路标记写入当前事务。

    为什么用 `set_config(..., true)`（事务级）而不是会话级：
    连接池会把同一条连接交给下一个请求，会话级 GUC 会残留上一个租户的值，
    形成最隐蔽的串租户。事务级设置在提交或回滚时自动失效，天然没有这个风险。

    未绑定租户时写入空串：策略里 `tenant_id = ''` 恒不成立，读返回空集、
    写被拒绝——**失败要闭，不能默认放行**。
    """

    if not rls_enabled():
        return
    if connection is None:
        # 事务已失败（等待回滚）时不要再碰连接：此时任何语句都会抛
        # PendingRollbackError，把真正的错误（例如策略拒绝写入）盖掉。
        if not session.is_active:
            return
        if not session.in_transaction():
            # 还没有事务：等 after_begin 事件触发时再写
            return
        conn = session.connection()
    else:
        # after_begin 传入的连接：此刻 Session 的事务状态尚未标记为活动，
        # 不能用 is_active 判断，否则会漏掉每个事务的第一次注入。
        conn = connection
    if conn.dialect.name != "postgresql":
        return

    from app.core.tenant_context import BYPASS_KEY, INFO_KEY

    context = session.info.get(INFO_KEY)
    tenant = str(getattr(context, "tenant_id", "") or "")
    bypass = "on" if session.info.get(BYPASS_KEY) else "off"
    conn.execute(
        text("select set_config(:name, :value, true)"),
        {"name": RLS_TENANT_SETTING, "value": tenant},
    )
    conn.execute(
        text("select set_config(:name, :value, true)"),
        {"name": RLS_BYPASS_SETTING, "value": bypass},
    )


@event.listens_for(Session, "after_begin")
def _apply_rls_on_begin(session, _transaction, connection):  # noqa: ANN001
    """每个事务开始时同步一次 GUC。

    放在这里而不是只在鉴权依赖里设一次，是因为同一个 Session 可能先后开多个
    事务（例如登录时先查账号、再写审计），每个新事务都必须重新注入。
    """

    apply_rls_context(session, connection)


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection, _record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=15000")
        finally:
            cursor.close()


def build_engine(settings: Settings | None = None) -> Engine:
    settings = settings or get_settings()
    url = settings.database_url
    if url.startswith("sqlite"):
        engine = create_engine(
            url,
            future=True,
            connect_args={"check_same_thread": False, "timeout": 15},
        )
        _configure_sqlite(engine)
        return engine
    # 会话时区钉成 UTC：应用按「朴素 UTC」读写，若服务器时区是本地时区，
    # 写入会被当成本地时间重新解释，时间整体偏移（例如 Asia/Shanghai 偏 8 小时）。
    # 钉在连接层比依赖服务器配置可靠，也让同一份代码在任何部署上行为一致。
    return create_engine(
        url,
        future=True,
        pool_pre_ping=True,
        pool_size=max(1, settings.db_pool_size),
        max_overflow=max(0, settings.db_max_overflow),
        # 池满时最多等 10 秒：默认 30 秒会让"连接池被挂住的连接占满"表现为
        # 请求排队半分钟，看起来像服务卡死。快速失败更容易被监控与重试逻辑识别。
        pool_timeout=10,
        # 定期回收连接：数据库被冻结时挂住的连接不会自己回来，
        # 回收保证它们不会永久占着池位（配合健康检查的硬超时使用）。
        pool_recycle=1800,
        # 三个参数都是在"数据库半死"时把不可用变成可读错误：
        #   connect_timeout          建连卡住时 5 秒内失败，而不是等 TCP 默认超时
        #   statement_timeout        语句卡住时按配置中断，线程与连接能回到池里
        #   idle_in_transaction...   事务里挂着不发语句的连接不会永久占着行锁
        # 时区必须显式钉 UTC：应用按「朴素 UTC」读写，服务器时区非 UTC 时写入会整体偏移。
        connect_args={
            "connect_timeout": max(1, settings.db_connect_timeout_seconds),
            # libpq 的 tcp_user_timeout：对端在这么多毫秒内没有任何数据就断开连接。
            # 这一项才是"数据库被冻结时请求不会挂死"的关键——statement_timeout
            # 依赖服务端开始执行，而冻结的进程根本不会读请求。
            "tcp_user_timeout": max(1000, settings.db_socket_timeout_ms),
            "options": (
                "-c timezone=UTC"
                f" -c statement_timeout={max(1000, settings.db_statement_timeout_ms)}"
                " -c idle_in_transaction_session_timeout=60000"
            ),
        },
    )


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _session_factory


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI 依赖。"""

    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def reset_engine() -> None:
    """测试用：丢弃现有连接池。"""

    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def ping(timeout_seconds: float = 3.0) -> bool:
    """探活：带硬超时，绝不让健康检查把请求拖住。

    为什么需要应用层超时：数据库"进程被冻结/容器被 pause"时，TCP 仍是通的
    （内核照常 ACK），`tcp_user_timeout` 不会触发；`statement_timeout` 也要等
    服务端开始执行才计时。结果是 SELECT 1 永远不返回——实测健康检查能挂到
    客户端超时（90 秒以上）。

    这里的取舍：超时就把这一轮判定为不可用（返回 False），把等待限制在
    timeout_seconds。挂住的那条连接会一直占着，直到数据库恢复或连接被回收；
    因此连接池的 pool_recycle 必须设成有限值（见 build_engine）。
    """

    engine = get_engine()
    if engine.dialect.name == "sqlite":
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001
            return False

    result: dict[str, bool] = {"ok": False}

    def _probe() -> None:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            result["ok"] = True
        except Exception:  # noqa: BLE001
            result["ok"] = False

    worker = threading.Thread(target=_probe, name="db-ping", daemon=True)
    worker.start()
    worker.join(timeout_seconds)
    return result["ok"]


def dialect_name() -> str:
    return get_engine().dialect.name
