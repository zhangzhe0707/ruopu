-- 流程编排能力域补充索引（表由 ORM 元数据创建）
CREATE INDEX IF NOT EXISTS ix_wf_ver_wf ON workflow_versions (tenant_id, workflow_id, version);
CREATE INDEX IF NOT EXISTS ix_wf_tasks_status ON human_tasks (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_wf_tasks_run ON human_tasks (tenant_id, run_id);
CREATE INDEX IF NOT EXISTS ix_wf_traces_run ON workflow_traces (tenant_id, run_id, seq);
CREATE INDEX IF NOT EXISTS ix_wf_release_wf ON workflow_releases (tenant_id, workflow_id, status);
CREATE INDEX IF NOT EXISTS ix_wf_role_wf ON workflow_roles (tenant_id, workflow_id);
