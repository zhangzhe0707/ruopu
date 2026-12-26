-- 回合权威状态（SQLite）。
-- ORM 元数据也会建表；本脚本保证已有库在升级时补齐该表与索引，且可重复执行。
CREATE TABLE IF NOT EXISTS runtime_turns (
  turn_id VARCHAR(64) PRIMARY KEY,
  tenant_id VARCHAR(64) NOT NULL,
  session_id VARCHAR(64) NOT NULL,
  user_id VARCHAR(64) NOT NULL DEFAULT '',
  status VARCHAR(24) NOT NULL DEFAULT 'pending',
  claim_token VARCHAR(64) NOT NULL DEFAULT '',
  started_at DATETIME,
  heartbeat_at DATETIME,
  finished_at DATETIME,
  error VARCHAR(600) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_runtime_turns_status ON runtime_turns (status, heartbeat_at);
CREATE INDEX IF NOT EXISTS ix_runtime_turns_session ON runtime_turns (tenant_id, session_id);
