-- 运行时会话表（PostgreSQL 会话后端）。
--
-- 为什么放在后端迁移里，而不是继续让 Node 侧 `CREATE TABLE IF NOT EXISTS`：
-- 生产用最小权限角色（ruopu_app）连接，它没有 schema 的 CREATE 权限；
-- `CREATE TABLE IF NOT EXISTS` 也会先做权限检查并报 permission denied。
-- 因此表必须由迁移（所有者身份）建好，运行时就只管读写。
--
-- 该表有 tenant_id，随后由 scripts/pg_rls_setup.py 一并纳入行级安全。
CREATE TABLE IF NOT EXISTS runtime_sessions (
  session_id TEXT PRIMARY KEY,
  tenant_id  TEXT NOT NULL,
  user_id    TEXT NOT NULL,
  payload    TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_runtime_sessions_owner
  ON runtime_sessions (tenant_id, user_id, updated_at DESC);
