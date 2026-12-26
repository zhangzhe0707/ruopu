-- FDE 实施台账补充索引（表结构由 ORM 元数据创建；SQLite 无行级安全）。

CREATE INDEX IF NOT EXISTS ix_fde_runs_project_started
  ON fde_runs (project_id, started_at);

CREATE INDEX IF NOT EXISTS ix_fde_events_run_occurred
  ON fde_run_events (run_id, occurred_at_ms);

CREATE INDEX IF NOT EXISTS ix_fde_checklist_project_stage
  ON fde_checklist_items (project_id, stage);

CREATE INDEX IF NOT EXISTS ix_fde_evidence_project_created
  ON fde_evidence (project_id, created_at);
