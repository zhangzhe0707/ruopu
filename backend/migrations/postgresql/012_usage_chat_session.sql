-- 任务级费用归集：平台任务号索引（列为可空，历史流水保持 NULL）
CREATE INDEX IF NOT EXISTS ix_usage_records_chat_session_id ON usage_records (chat_session_id);
