#!/usr/bin/env python
"""在真实 PostgreSQL 上启用租户行级安全：建最小权限角色、授权、应用策略。

为什么需要这个脚本，而不是一段 SQL：
1) **超级用户会绕过 RLS**，连 FORCE 也拦不住。只在库里建策略、继续用安装时的
   超级用户连接，等于「开了但没生效」，而且不会报任何错。所以必须同时创建
   ruopu_app（NOSUPERUSER NOBYPASSRLS）并把连接切过去。
2) 最小权限需要「表已存在后再授权」：迁移 → 授权 → 策略，顺序不能反。
3) 策略变更要可回滚：--disable 会把策略删掉并关闭 RLS，库回到启用前状态。

用法（在 ruopu 目录）：
    # 以所有者身份连接（能建表、能建角色）
    DATABASE_URL="postgresql+psycopg://owner:...@127.0.0.1:5432/ruopu" \
    RUOPU_APP_PASSWORD="强口令" \
      .venv/Scripts/python.exe scripts/pg_rls_setup.py --apply

    # 仅建角色与授权，不动策略
    .venv/Scripts/python.exe scripts/pg_rls_setup.py

    # 回滚
    .venv/Scripts/python.exe scripts/pg_rls_setup.py --disable

测试库需要 TRUNCATE 权限（用例之间清表），加 --test-grants；生产不要加。
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import db  # noqa: E402
from app.core.config import get_settings  # noqa: E402

RLS_SQL = ROOT / "backend" / "migrations" / "postgresql" / "optional" / "008_rls.sql"
ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def _ident(conn, name: str) -> str:
    """用 PostgreSQL 自己的 format() 做标识符/字面量转义，不手工拼引号。"""

    # 显式 cast：format() 的参数是"unknown"类型，不 cast 会报 could not determine data type
    return conn.execute(text("select format('%I', cast(:v as text))"), {"v": name}).scalar()


def _literal(conn, value: str) -> str:
    return conn.execute(text("select format('%L', cast(:v as text))"), {"v": value}).scalar()


def app_password(settings) -> tuple[str, str]:
    """返回 (口令, 来源)。优先环境变量；没有就生成并落本地文件，只回显路径。"""

    value = os.environ.get("RUOPU_APP_PASSWORD", "").strip()
    if value:
        return value, "env:RUOPU_APP_PASSWORD"
    path = settings.data_dir / ".pg_app_password"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        stored = path.read_text(encoding="utf-8").strip()
        if stored:
            return stored, f"file:{path}"
    generated = secrets.token_urlsafe(24)
    path.write_text(generated, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return generated, f"file:{path}"


def ensure_role(conn, role: str, password: str | None, *, test_grants: bool) -> None:
    exists = conn.execute(text("select 1 from pg_roles where rolname = :r"), {"r": role}).scalar()
    ident = _ident(conn, role)
    if not exists:
        conn.execute(text(f"CREATE ROLE {ident} LOGIN"))
        check(True, "角色已创建", role)
    else:
        check(True, "角色已存在（沿用）", role)

    # 属性每次都纠正：有人手工把角色提权成超级用户，这里会重新压回普通角色。
    conn.execute(text(f"ALTER ROLE {ident} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"))
    if password:
        stmt = conn.execute(
            text("select format('ALTER ROLE %I PASSWORD %L', cast(:r as text), cast(:p as text))"),
            {"r": role, "p": password},
        ).scalar()
        conn.execute(text(stmt))

    attrs = conn.execute(
        text("select rolsuper, rolbypassrls, rolcanlogin from pg_roles where rolname = :r"),
        {"r": role},
    ).one()
    superuser, bypass, can_login = attrs
    check(not superuser, "角色不是超级用户（否则会绕过全部策略）", f"rolsuper={superuser}")
    check(not bypass, "角色没有 BYPASSRLS", f"rolbypassrls={bypass}")
    check(bool(can_login), "角色可登录", f"rolcanlogin={can_login}")

    database = conn.execute(text("select current_database()")).scalar()
    conn.execute(text(f"GRANT CONNECT ON DATABASE {_ident(conn, database)} TO {ident}"))
    conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {ident}"))
    conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {ident}"))
    conn.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {ident}"))
    # 之后新建的表也自动授权，避免每次加表都忘了补 GRANT
    conn.execute(
        text(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ident}"
        )
    )
    conn.execute(
        text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {ident}")
    )
    if test_grants:
        conn.execute(text(f"GRANT TRUNCATE ON ALL TABLES IN SCHEMA public TO {ident}"))
        check(True, "已授予 TRUNCATE（仅测试库）", "用例之间需要清表")
    check(True, "已授予 DML 与序列权限", database)


def apply_rls(conn) -> None:
    conn.execute(text(RLS_SQL.read_text(encoding="utf-8")))
    enabled, policies = conn.execute(
        text(
            "select count(*) filter (where relrowsecurity), count(*) "
            "from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind = 'r'"
        )
    ).one()
    policy_count = conn.execute(
        text("select count(*) from pg_policies where schemaname = 'public'")
    ).scalar()
    check(int(enabled) > 0, "策略已应用", f"启用 RLS 的表 {enabled} 张，策略 {policy_count} 条")

    # 抽查一张业务表与 tenants：两者归属列不同，最容易只覆盖一半
    for table, column in (("users", "tenant_id"), ("tenants", "id")):
        row = conn.execute(
            text(
                "select polqual is not null, polwithcheck is not null "
                "from pg_policy p join pg_class c on c.oid = p.polrelid "
                "where c.relname = :t limit 1"
            ),
            {"t": table},
        ).first()
        ok = bool(row and row[0] and row[1])
        check(ok, f"{table} 同时约束读与写（{column}）", f"row={row}")


def disable_rls(conn) -> None:
    conn.execute(
        text(
            """
            DO $$
            DECLARE
                rec record;
            BEGIN
                FOR rec IN
                    SELECT c.relname, p.polname
                    FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                LOOP
                    EXECUTE format('DROP POLICY IF EXISTS %I ON %I', rec.polname, rec.relname);
                END LOOP;
                FOR rec IN
                    SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relrowsecurity
                LOOP
                    EXECUTE format('ALTER TABLE %I DISABLE ROW LEVEL SECURITY', rec.relname);
                END LOOP;
            END
            $$;
            """
        )
    )
    policies = conn.execute(text("select count(*) from pg_policies where schemaname = 'public'")).scalar()
    enabled = conn.execute(
        text(
            "select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind = 'r' and c.relrowsecurity"
        )
    ).scalar()
    check(policies == 0 and enabled == 0, "策略已回滚", f"policies={policies} tables={enabled}")


def dsn_template(role: str) -> str:
    parts = urlsplit(get_settings().database_url)
    return urlunsplit((parts.scheme, f"{role}:<口令>@{parts.hostname}:{parts.port or 5432}{parts.path}", "", "", ""))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", default="ruopu_app")
    parser.add_argument("--apply", action="store_true", help="应用 RLS 策略")
    parser.add_argument("--disable", action="store_true", help="删除策略并关闭 RLS")
    parser.add_argument("--test-grants", action="store_true", help="额外授予 TRUNCATE（仅测试库）")
    parser.add_argument("--migrate", action="store_true", help="先以当前身份跑迁移")
    parser.add_argument("--no-password", action="store_true", help="不改动现有口令")
    args = parser.parse_args()

    if not ROLE_RE.match(args.role):
        print(f"角色名不合法：{args.role}")
        return 2

    settings = get_settings()
    if settings.is_sqlite:
        print("DATABASE_URL 指向 SQLite：行级安全只在 PostgreSQL 上生效，未执行任何操作")
        return 2

    password = None
    source = ""
    if not args.no_password:
        password, source = app_password(settings)

    if args.migrate:
        from app.core.migrations import ensure_schema

        ensure_schema()
        check(True, "迁移已执行（所有者身份）")

    with db.get_engine().begin() as conn:
        ensure_role(conn, args.role, password, test_grants=args.test_grants)
        if args.apply:
            apply_rls(conn)
        if args.disable:
            disable_rls(conn)

    passed = sum(1 for ok, *_ in results if ok)
    print()
    if password:
        print(f"应用角色口令来源：{source}（未回显）")
    print(f"应用连接串模板：{dsn_template(args.role)}")
    print("切换方式：DATABASE_URL 指向上面的角色，并设置 RLS_ENABLED=1、MIGRATE_ON_STARTUP=0")
    print(f"总计 {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
