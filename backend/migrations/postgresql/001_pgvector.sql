-- PostgreSQL：向量扩展。
--
-- 行级安全（RLS）不在这里创建：它是可选的纵深防御，需要应用在事务里注入
-- `SET LOCAL app.tenant_id`；未注入时 FORCE RLS 会让所有查询返回空，
-- 直接开等于把系统锁死。因此 RLS 单独放在 optional/008_rls.sql，
-- 由 scripts/pg_rls_verify.py 在真库上验证后才建议开启。
CREATE EXTENSION IF NOT EXISTS vector;
