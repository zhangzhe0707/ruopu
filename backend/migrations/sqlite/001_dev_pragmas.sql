-- SQLite 开发模式补充：WAL 与外键在连接层已开启，这里记录业务索引。
CREATE INDEX IF NOT EXISTS ix_users_email ON users (email);

