"""建表与分方言迁移执行器。

表结构由 ORM 元数据生成（SQLite 与 PostgreSQL 通用），
方言相关的补充对象（pgvector 扩展、行级安全策略、SQLite PRAGMA）
以 SQL 文件放在 migrations/<dialect>/ 下，按文件名顺序执行并记录。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from sqlalchemy import text

from app.core import db
from app.core.config import get_settings
from app.models import Base

logger = logging.getLogger("ruopu.migrations")

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_ROOT = BACKEND_ROOT / "migrations"

# 迁移脚本里的占位符（目前只有向量维度）：数据库列宽必须与真实嵌入模型一致，
# 但这个值属于部署配置，不该写死在 SQL 里。
PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")
# PostgreSQL 的 dollar-quoted 块（DO $$ … $$ / $body$ … $body$）
DOLLAR_TAG = re.compile(r"\$\$|\$[A-Za-z_][A-Za-z0-9_]*\$")


def _ensure_history_table(engine) -> None:  # noqa: ANN001
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " name VARCHAR(200) PRIMARY KEY,"
                " applied_at VARCHAR(40) NOT NULL)"
            )
        )


def _applied(conn, dialect: str) -> set[str]:  # noqa: ANN001
    rows = conn.execute(
        text("SELECT name FROM schema_migrations WHERE name LIKE :prefix"), {"prefix": f"{dialect}/%"}
    )
    return {row[0] for row in rows}


# 建表之后再新增的列：(表, 列, 列定义)。create_all 只建缺失的表，不会改已有表；
# 而 SQLite 不支持 `ADD COLUMN IF NOT EXISTS`，所以用 inspector 判断后再 ALTER，
# 两种方言都幂等，不必为「加一列」维护两份迁移脚本。
ADDITIVE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("rerank_results", "model_score", "FLOAT NOT NULL DEFAULT 0"),
    ("rerank_results", "rerank_mode", "VARCHAR(16) NOT NULL DEFAULT 'rules'"),
    # 评测集升级（2026-11-24）：金标准事实、出处锚点、答案级指标
    ("eval_sets", "corpus_note", "TEXT NOT NULL DEFAULT ''"),
    ("eval_items", "gold_facts", "TEXT NOT NULL DEFAULT '[]'"),
    ("eval_items", "source_ref", "VARCHAR(300) NOT NULL DEFAULT ''"),
    ("eval_runs", "answer_accuracy", "FLOAT NOT NULL DEFAULT 0"),
    ("eval_runs", "judge_mode", "VARCHAR(32) NOT NULL DEFAULT 'retrieval-only'"),
    ("eval_runs", "avg_latency_ms", "INTEGER NOT NULL DEFAULT 0"),
    # BYOK 加密凭据（2026-11-26）：由环境变量名升级为可自助录入的加密存储
    ("tenant_model_configs", "secret_ciphertext", "TEXT NOT NULL DEFAULT ''"),
    ("tenant_model_configs", "secret_hint", "VARCHAR(32) NOT NULL DEFAULT ''"),
    # 拒答需要绝对信号（2026-11-29）：融合分按查询内最高分归一化，
    # 任何问题的头名都接近 1.0，单靠 min_score 拦不住无关问题。
    ("retrieval_strategies", "min_coverage", "FLOAT NOT NULL DEFAULT 0.25"),
    # 入站 Webhook 幂等（2026-12-03）：重试会重复入库，需要幂等键与内容指纹
    ("sync_jobs", "idem_key", "VARCHAR(120) NOT NULL DEFAULT ''"),
    ("sync_jobs", "content_sha256", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ("sync_jobs", "document_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
    # 任务级费用（2026-12-27）：用量流水原先只有运行时会话号，无法归集到平台任务
    ("usage_records", "chat_session_id", "VARCHAR(64)"),
)


def _ensure_additive_columns(engine) -> list[str]:  # noqa: ANN001
    from sqlalchemy import inspect

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    added: list[str] = []
    with engine.begin() as conn:
        for table, column, ddl in ADDITIVE_COLUMNS:
            if table not in tables:
                continue
            if column in {item["name"] for item in inspector.get_columns(table)}:
                continue
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            added.append(f"{table}.{column}")
    return added


def ensure_schema(*, verbose: bool = False) -> list[str]:
    """幂等建表 + 执行方言迁移。返回本次新执行的迁移名。"""

    engine = db.get_engine()
    dialect = engine.dialect.name
    Base.metadata.create_all(engine)
    added = _ensure_additive_columns(engine)
    if added and verbose:
        logger.info("已补新增列：%s", ", ".join(added))
    _ensure_history_table(engine)

    directory = MIGRATIONS_ROOT / dialect
    executed: list[str] = []
    if not directory.is_dir():
        return executed

    with engine.begin() as conn:
        done = _applied(conn, dialect)
        for path in sorted(directory.glob("*.sql")):
            name = f"{dialect}/{path.name}"
            if name in done:
                continue
            sql = _render(path.read_text(encoding="utf-8"))
            for statement in _split_statements(sql):
                conn.execute(text(statement))
            conn.execute(
                text("INSERT INTO schema_migrations (name, applied_at) VALUES (:name, :at)"),
                {"name": name, "at": str(__import__("time").time())},
            )
            executed.append(name)
            if verbose:
                logger.info("已执行迁移 %s", name)
    return executed


def _render(sql: str) -> str:
    """替换迁移脚本里的部署期占位符。"""

    settings = get_settings()
    values = {"embedding_dim": str(settings.embedding_dim)}

    def _sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError(f"迁移脚本使用了未知占位符 {{{{{name}}}}}")
        return values[name]

    return PLACEHOLDER.sub(_sub, sql)


def _advance_dollar_state(line: str, state: str | None) -> str | None:
    """跟踪一行的 dollar-quote 状态；返回行末仍处于打开状态的标签（或 None）。"""

    index = 0
    while True:
        if state is None:
            match = DOLLAR_TAG.search(line, index)
            if not match:
                return None
            state = match.group(0)
            index = match.end()
        else:
            found = line.find(state, index)
            if found < 0:
                return state
            index = found + len(state)
            state = None


def _split_statements(sql: str) -> list[str]:
    """按分号切分，跳过注释与空语句。

    dollar-quoted 块（`DO $$ … $$`）内部本来就有分号，按行尾分号切会把块切碎，
    真库上会报 `unterminated dollar-quoted string`。所以要先跟踪标签状态，
    只在「不在块内」时才以分号断句。
    """

    statements: list[str] = []
    buffer: list[str] = []
    state: str | None = None

    for raw in sql.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if state is None and (stripped.startswith("--") or not stripped):
            continue
        buffer.append(line)
        state = _advance_dollar_state(line, state)
        if state is None and stripped.endswith(";"):
            statement = "\n".join(buffer).strip()
            statement = statement[:-1].rstrip()
            if statement:
                statements.append(statement)
            buffer = []

    tail = "\n".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements
