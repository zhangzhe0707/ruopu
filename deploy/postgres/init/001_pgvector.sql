-- 生产库初始化：只装扩展。
--
-- 这里刻意不再建任何 RLS 策略。原因有三条，都是踩过的坑：
--   1) 初始化脚本在 backend 建表之前执行，表还不存在，循环会静默跳过；
--   2) 早期版本用的会话变量是 `ruopu.tenant_id`，应用实际注入的是
--      `app.tenant_id`——策略建出来也永远不匹配，等于把库锁死或形同虚设；
--   3) 行级安全必须由「非超级用户角色 + 逐表策略 + 授权」一起完成，
--      统一交给 scripts/pg_rls_setup.py（容器里是 migrate 步骤）执行并自检。
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
