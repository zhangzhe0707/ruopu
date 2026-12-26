-- fde_run_events.occurred_at_ms 存 Unix 毫秒时间戳（约 1.8e12），超出 INTEGER 上限（约 2.1e9）。
-- SQLite 不校验整数宽度所以一直没暴露；PostgreSQL 上带真实事件时间戳的上报会直接报
-- NumericValueOutOfRange。新建库由 ORM 的 BigInteger 直接建列，这里只修已有库。
ALTER TABLE fde_run_events
  ALTER COLUMN occurred_at_ms TYPE BIGINT;
