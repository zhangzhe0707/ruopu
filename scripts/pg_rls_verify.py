#!/usr/bin/env python
"""在真实 PostgreSQL 上验证可选的租户行级安全（migrations/postgresql/optional/008_rls.sql）。

为什么单独成脚本、不并入 pytest：
RLS 是 DDL 级的全局开关。一旦启用而未注入 `app.tenant_id`，所有租户表都会
返回空集——把这种开关放进共享测试库会污染其它用例。这里在专属验证结束时
主动回滚（DROP POLICY + DISABLE RLS），库会回到验证前的状态。

一个必须记住的前提：**超级用户会绕过 RLS，连 FORCE 也拦不住**。
因此本脚本会用超级用户建表、用一个非超级用户角色 `ruopu_app` 做隔离验证；
生产部署同样应当让应用使用非超级用户。

用法（在 ruopu 目录）：
    .venv/Scripts/python.exe scripts/pg_rls_verify.py
需要 DATABASE_URL 指向一个已迁移的 PostgreSQL 库（连接账号需有建角色权限）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
RLS_SQL = ROOT / "backend" / "migrations" / "postgresql" / "optional" / "008_rls.sql"
APP_ROLE = "ruopu_app"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def ensure_two_tenants() -> None:
    """库里租户不足时用真实注册接口补足，保证验证有可比对的数据。"""

    sys.path.insert(0, str(ROOT / "backend"))
    from fastapi.testclient import TestClient

    from app.core import db
    from app.core.config import reload_settings
    from app.main import create_app

    reload_settings()
    db.reset_engine()
    with db.get_engine().connect() as conn:
        existing = conn.execute(text("select count(*) from tenants")).scalar()
    if existing >= 2:
        return

    with TestClient(create_app()) as client:
        for index in range(2 - existing):
            response = client.post(
                "/api/auth/register",
                json={
                    "email": f"rls{index}@verify.test",
                    "password": "Passw0rd!",
                    "display_name": f"RLS {index}",
                    "tenant_name": f"RLS 租户 {index}",
                },
            )
            check(response.status_code == 200, f"补建验证租户 #{index}", response.text[:80])


def ensure_app_role(admin, password: str) -> None:
    """建一个只有数据权限、没有超级权限的应用角色，用于验证 RLS 真的生效。"""

    safe = password.replace("'", "''")
    with admin.begin() as conn:
        exists = conn.execute(
            text("select 1 from pg_roles where rolname = :name"), {"name": APP_ROLE}
        ).scalar()
        if not exists:
            conn.execute(text(f"create role {APP_ROLE} login password '{safe}'"))
        conn.execute(text(f"grant usage on schema public to {APP_ROLE}"))
        conn.execute(text(f"grant select, insert, update, delete on all tables in schema public to {APP_ROLE}"))
        conn.execute(text(f"grant usage, select on all sequences in schema public to {APP_ROLE}"))


def drop_app_role(admin) -> None:
    with admin.begin() as conn:
        conn.execute(text(f"drop owned by {APP_ROLE}"))
        conn.execute(text(f"drop role if exists {APP_ROLE}"))


def main() -> int:
    url_text = os.environ.get("DATABASE_URL", "").strip()
    if not url_text.startswith("postgresql"):
        print("DATABASE_URL 必须指向 PostgreSQL")
        return 2
    url = make_url(url_text)
    if not url.password:
        print("DATABASE_URL 需要带口令，用于创建应用角色")
        return 2

    ensure_two_tenants()

    admin = create_engine(url_text, future=True)
    if admin.dialect.name != "postgresql":
        print("当前连接不是 PostgreSQL")
        return 2

    with admin.begin() as conn:
        tenants = conn.execute(text("select id from tenants order by created_at limit 2")).scalars().all()
    if len(tenants) < 2:
        print("库里至少需要两个租户才能验证隔离语义")
        return 2
    tenant_a, tenant_b = tenants[0], tenants[1]

    ensure_app_role(admin, url.password)
    app = create_engine(
        url.set(username=APP_ROLE), future=True, connect_args={"options": "-c timezone=UTC"}
    )

    try:
        # 基线：启用 RLS 之前，应用角色应能看到全部数据
        with app.begin() as conn:
            total = conn.execute(text("select count(*) from users")).scalar()
        check(total >= 2, "启用 RLS 前应用角色可见全部用户", f"rows={total}")

        with admin.begin() as conn:
            conn.execute(text(RLS_SQL.read_text(encoding="utf-8")))
            enabled = conn.execute(
                text(
                    "select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                    "where n.nspname = 'public' and c.relrowsecurity"
                )
            ).scalar()
            check(enabled > 0, "RLS 已在租户表上启用", f"tables={enabled}")

        # 0) 超级用户绕过 RLS：这正是生产必须用非超级用户的原因
        with admin.begin() as conn:
            conn.execute(text("select set_config('app.tenant_id', :tid, true)"), {"tid": tenant_a})
            visible = conn.execute(text("select count(*) from users")).scalar()
            check(True, "超级用户会绕过 RLS（记录该事实）", f"superuser visible={visible}（不受策略约束）")

        # 1) 注入 tenant_a
        with app.begin() as conn:
            conn.execute(text("select set_config('app.tenant_id', :tid, true)"), {"tid": tenant_a})
            visible = conn.execute(text("select count(*) from users")).scalar()
            foreign = conn.execute(
                text("select count(*) from users where tenant_id <> :tid"), {"tid": tenant_a}
            ).scalar()
            check(
                visible >= 1 and foreign == 0,
                "注入 tenant_a 时看不到其它租户的用户",
                f"visible={visible} foreign={foreign}",
            )

        # 2) 注入 tenant_b
        with app.begin() as conn:
            conn.execute(text("select set_config('app.tenant_id', :tid, true)"), {"tid": tenant_b})
            foreign = conn.execute(
                text("select count(*) from users where tenant_id <> :tid"), {"tid": tenant_b}
            ).scalar()
            check(foreign == 0, "注入 tenant_b 时看不到其它租户的用户", f"foreign={foreign}")

        # 3) 不注入：FORCE RLS 下应为 0 行（这也说明为什么默认不开）
        with app.begin() as conn:
            visible = conn.execute(text("select count(*) from users")).scalar()
            check(visible == 0, "未注入租户时返回 0 行（证明策略真的在生效）", f"visible={visible}")
    finally:
        # 复原：删除策略、关闭 RLS、回收临时角色
        with admin.begin() as conn:
            rows = conn.execute(
                text(
                    "select tablename, policyname from pg_policies where schemaname = 'public' "
                    "and policyname like '%_tenant_isolation'"
                )
            ).all()
            for tablename, policyname in rows:
                conn.execute(text(f'drop policy if exists "{policyname}" on "{tablename}"'))
                conn.execute(text(f'alter table "{tablename}" disable row level security'))
            left = conn.execute(text("select count(*) from pg_policies where schemaname='public'")).scalar()
            check(left == 0, "验证后已复原（策略清零，RLS 关闭）", f"policies={left}")
        drop_app_role(admin)
        app.dispose()
        admin.dispose()

    passed = sum(1 for ok, _, _ in results if ok)
    print(f"\n总计 {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
