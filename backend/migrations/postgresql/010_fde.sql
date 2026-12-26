-- FDE 实施台账补充索引（表结构由 ORM 元数据创建）。
--
-- 注意：这些表都带 tenant_id，但 RLS 策略是 pg_rls_setup.py 按「当前库里含 tenant_id
-- 的列」动态生成的。迁移只负责建表，策略要在迁移之后重跑一次：
--     DATABASE_URL=... RUOPU_APP_PASSWORD=... python scripts/pg_rls_setup.py --apply
-- 否则新表会处于「有隔离列、无隔离策略」的状态——读得到全部租户，且不会报错。

CREATE INDEX IF NOT EXISTS ix_fde_runs_project_started
  ON fde_runs (project_id, started_at DESC);

CREATE INDEX IF NOT EXISTS ix_fde_events_run_occurred
  ON fde_run_events (run_id, occurred_at_ms);

CREATE INDEX IF NOT EXISTS ix_fde_checklist_project_stage
  ON fde_checklist_items (project_id, stage);

CREATE INDEX IF NOT EXISTS ix_fde_evidence_project_created
  ON fde_evidence (project_id, created_at DESC);

CREATE INDEX IF NOT EXISTS ix_fde_stage_records_project_stage
  ON fde_stage_records (project_id, stage);
