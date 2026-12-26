-- 可选：租户行级安全（纵深防御）。默认不执行，由 scripts/pg_rls_setup.py 应用。
--
-- 三条前提，缺一条这层防护就是装饰：
--   1) 应用必须以**非超级用户**连接。SUPERUSER 与 BYPASSRLS 角色会无条件绕过全部
--      策略，连 FORCE 也拦不住；脚本会创建 ruopu_app（NOSUPERUSER NOBYPASSRLS）。
--   2) 每个事务由应用写入 app.tenant_id（见 app/core/db.py，事务级 set_config）。
--      未写入时策略求值为 NULL，读返回空集、写被拒绝——失败要闭。
--   3) 显式跨租户路径（注册、登录查账号、API Key 解析、运营台、启动对账）写入
--      app.rls_bypass='on'；其余业务代码不得设置它。
--
-- USING 管「看得到什么」，WITH CHECK 管「写得进什么」。只写 USING 会出现
-- 「读不到别人的行，却能插入一个别人的 tenant_id」这种错位。
DO $$
DECLARE
    tbl text;
BEGIN
    FOR tbl IN
        SELECT table_name FROM information_schema.columns
        WHERE table_schema = 'public' AND column_name = 'tenant_id'
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', tbl);
        -- 先删后建：策略定义变更时重复执行才不会静默沿用旧版本
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', tbl || '_tenant_isolation', tbl);
        EXECUTE format(
            'CREATE POLICY %I ON %I '
            'USING (tenant_id = current_setting(''app.tenant_id'', true) '
            '       OR current_setting(''app.rls_bypass'', true) = ''on'') '
            'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true) '
            '            OR current_setting(''app.rls_bypass'', true) = ''on'')',
            tbl || '_tenant_isolation', tbl
        );
    END LOOP;

    -- 租户表本身没有 tenant_id，归属列是 id。不单独处理的话，登录时
    -- 「按租户 id 读租户」会被自己挡掉，看起来像账号不存在。
    EXECUTE 'ALTER TABLE tenants ENABLE ROW LEVEL SECURITY';
    EXECUTE 'ALTER TABLE tenants FORCE ROW LEVEL SECURITY';
    EXECUTE 'DROP POLICY IF EXISTS tenants_self_isolation ON tenants';
    EXECUTE 'CREATE POLICY tenants_self_isolation ON tenants '
            'USING (id = current_setting(''app.tenant_id'', true) '
            '       OR current_setting(''app.rls_bypass'', true) = ''on'') '
            'WITH CHECK (id = current_setting(''app.tenant_id'', true) '
            '            OR current_setting(''app.rls_bypass'', true) = ''on'')';
END
$$;
