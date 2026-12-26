-- 数据源接入能力域（PostgreSQL 分支）
-- 表结构由 ORM 元数据创建；此处只补查询索引与租户维度约束说明。
CREATE INDEX IF NOT EXISTS ix_src_tenant_status ON data_sources (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_conn_source ON data_source_connectors (tenant_id, source_id);
CREATE INDEX IF NOT EXISTS ix_sync_job_source ON sync_jobs (tenant_id, source_id, created_at);
CREATE INDEX IF NOT EXISTS ix_sync_run_job ON sync_runs (tenant_id, job_id);
CREATE INDEX IF NOT EXISTS ix_dead_source_status ON sync_dead_letters (tenant_id, source_id, status);
CREATE INDEX IF NOT EXISTS ix_lineage_source ON source_lineage (tenant_id, source_id, created_at);
CREATE INDEX IF NOT EXISTS ix_snapshot_source ON source_snapshots (tenant_id, source_id, path);
