"""测试夹具：临时 SQLite 库（默认）或真实 PostgreSQL（RUOPU_TEST_DATABASE_URL）。"""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# 设置该变量即整套用例跑在真实 PostgreSQL 上：建表与迁移只做一次，
# 每个用例之间用 TRUNCATE 复位，避免为 300 个用例反复建库。
PG_URL = os.environ.get("RUOPU_TEST_DATABASE_URL", "").strip()
# 开启后用最小权限角色 + 行级安全跑整套用例。此时数据库必须已经由所有者迁移过
# （scripts/pg_rls_setup.py --migrate --apply），应用角色没有建表权限。
PG_RLS = os.environ.get("RUOPU_TEST_RLS", "").strip().lower() in {"1", "true", "yes", "on"}
SKIP_SCHEMA = os.environ.get("RUOPU_TEST_SKIP_SCHEMA", "").strip().lower() in {"1", "true", "yes", "on"}
_PG_PREPARED = False


def _truncate_all() -> None:
    """清空业务表但保留 schema_migrations，保证迁移不会重复执行。"""

    from sqlalchemy import text

    from app.core import db

    with db.get_engine().begin() as conn:
        tables = [
            row[0]
            for row in conn.execute(
                text(
                    "select tablename from pg_tables "
                    "where schemaname = 'public' and tablename <> 'schema_migrations'"
                )
            )
        ]
        if tables:
            joined = ", ".join(f'"{name}"' for name in tables)
            conn.execute(text(f"TRUNCATE {joined} RESTART IDENTITY CASCADE"))


def _prepare_pg() -> None:
    global _PG_PREPARED

    from app.core import db
    from app.core.migrations import ensure_schema

    if not _PG_PREPARED:
        if SKIP_SCHEMA:
            # 最小权限角色没有建表权限：schema 由 pg_rls_setup.py --migrate 预先建好
            pass
        else:
            ensure_schema()
        # 首个用例也要清表：上一个进程（或手工联调）留下的数据会让
        # 「未绑租户应读不到任何行」这类断言假失败。
        _truncate_all()
        _PG_PREPARED = True
    else:
        _truncate_all()


def _prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sales_mode: str) -> None:
    if PG_URL:
        monkeypatch.setenv("DATABASE_URL", PG_URL)
    else:
        monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("RUOPU_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SALES_MODE", sales_mode)
    monkeypatch.setenv("JWT_SECRET", "test-secret-key")
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "test-internal-token")
    # 离线用例不得读取本机 .env：真实凭据存在时，读 .env 会让用例打真实上游
    monkeypatch.setenv("RUOPU_SKIP_ENV_FILES", "1")
    # 显式设定，避免外部 shell 里的同名变量把普通用例带进行级安全模式
    monkeypatch.setenv("RLS_ENABLED", "1" if PG_RLS else "0")
    # 最小权限角色不能建表：应用启动时也不要尝试迁移
    monkeypatch.setenv("MIGRATE_ON_STARTUP", "0" if SKIP_SCHEMA else "1")
    # 沙箱必须停用：否则本机有 Docker 的机器跑用例时会真的起容器，
    # 结果就取决于环境而不是代码。真执行的验证走 scripts/sandbox_verify.py。
    monkeypatch.setenv("SANDBOX_EXECUTOR", "none")
    # 调度线程必须关掉：它每 30 秒扫一次真实库，会让用例之间互相干扰，
    # 也会让「本轮没有执行」这类断言变得不稳定。调度逻辑用 test_scheduler.py 直接调用验证。
    monkeypatch.setenv("SCHEDULER_ENABLED", "0")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("LLM_INPUT_PRICE_PER_1K", raising=False)
    monkeypatch.delenv("LLM_OUTPUT_PRICE_PER_1K", raising=False)
    monkeypatch.delenv("LLM_PRICE_CURRENCY", raising=False)
    # Windows 开发机常用用户环境变量提供真实模型凭据（LLM_* 的兜底别名）：
    # 不清掉的话，离线用例会静默打到真实上游并消耗额度。
    monkeypatch.delenv("HAIMACLOUD_API_HOST", raising=False)
    monkeypatch.delenv("HAIMACLOUD_API_Key", raising=False)
    monkeypatch.delenv("HAIMACLOUD_API_KEY", raising=False)
    # 私有化归属锚点由各用例按需设置：全局残留在 saas 用例里会让
    # 「未知账号不写进租户审计」的断言失效。
    monkeypatch.delenv("PRIVATE_OWNER_EMAIL", raising=False)

    from app.core import db
    from app.core.config import reload_settings

    reload_settings()
    db.reset_engine()

    if PG_URL:
        _prepare_pg()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    _prepare(tmp_path, monkeypatch, "saas")

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def private_client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    _prepare(tmp_path, monkeypatch, "private")

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def register_tenant(client, *, email: str, tenant_name: str, password: str = "Passw0rd!") -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": email.split("@")[0],
            "tenant_name": tenant_name,
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    payload["password"] = password
    payload["email"] = email
    return payload


def auth_headers(payload: dict) -> dict:
    return {"Authorization": f"Bearer {payload['access_token']}"}


@contextmanager
def tenant_session(tenant_id: str):
    """以某个租户的身份直接查库。

    开启行级安全后，「不绑租户直接查」会返回空集——这不是 bug，是策略在生效。
    测试要核对库里到底写了什么时，必须显式声明看的是哪个租户；用租户作用域
    而不是跨租户旁路，这样顺带验证了「这行确实属于该租户且对它可见」。
    """

    from app.core import db
    from app.core.tenant_context import TenantContext, bound

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=str(tenant_id), role="owner", via="test")):
            yield session


@contextmanager
def admin_session():
    """跨租户只读视角，用于「平台运营 / 启动对账」这类本就跨租户的断言。

    业务代码不得这样用；测试里用它读全局状态（例如引导创建的运维租户）。
    """

    from app.core import db
    from app.core.tenant_context import system_scope

    with db.session_scope() as session:
        with system_scope(session, "test_inspection"):
            yield session
