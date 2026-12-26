-- 回合权威状态（PostgreSQL）。
-- 与 SQLite 版字段一致，仅时间列使用 TIMESTAMPTZ；本脚本可重复执行。
CREATE TABLE IF NOT EXISTS runtime_turns (
  turn_id VARCHAR(64) PRIMARY KEY,
  tenant_id VARCHAR(64) NOT NULL,
  session_id VARCHAR(64) NOT NULL,
  user_id VARCHAR(64) NOT NULL DEFAULT '',
  status VARCHAR(24) NOT NULL DEFAULT 'pending',
  claim_token VARCHAR(64) NOT NULL DEFAULT '',
  started_at TIMESTAMPTZ,
  heartbeat_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  error VARCHAR(600) NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_runtime_turns_status ON runtime_turns (status, heartbeat_at);
CREATE INDEX IF NOT EXISTS ix_runtime_turns_session ON runtime_turns (tenant_id, session_id);
