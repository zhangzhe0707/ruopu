-- 成本计量能力域补充索引（表由 ORM 元数据创建）
CREATE INDEX IF NOT EXISTS ix_cost_alloc_run ON cost_allocations (tenant_id, run_id);
CREATE INDEX IF NOT EXISTS ix_cost_alloc_dim ON cost_allocations (tenant_id, dimension, key);
CREATE INDEX IF NOT EXISTS ix_invoice_lines_inv ON invoice_lines (tenant_id, invoice_id);
CREATE INDEX IF NOT EXISTS ix_usage_corr_usage ON usage_corrections (tenant_id, usage_id);
CREATE INDEX IF NOT EXISTS ix_budget_scope ON budgets (tenant_id, scope);
