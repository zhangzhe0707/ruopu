/**
 * 会话存储后端：SQLite（Node 24 内置 node:sqlite，不引入第三方依赖）。
 *
 * 表 runtime_sessions：
 *   session_id TEXT PRIMARY KEY
 *   tenant_id  TEXT NOT NULL
 *   user_id    TEXT NOT NULL
 *   payload    TEXT NOT NULL   —— 整份会话 JSON，与文件后端字节等价
 *   updated_at TEXT NOT NULL
 *
 * 两条硬约束：
 *   1. 读取一律 `WHERE session_id = ? AND tenant_id = ? AND user_id = ?`，
 *      不存在「只按 session_id 读」的入口，跨租户因此必然落空。
 *   2. 写入是 upsert，但带 `tenant_id = excluded.tenant_id AND user_id = excluded.user_id`
 *      条件：即使 session_id 撞车，也不会把别的租户的行覆盖掉，宁可报错。
 *
 * 多实例共享：SQLite 适合单机多进程串行写入，不适合跨机器。跨实例共享需要
 * PostgreSQL 后端，接口位置见 src/store/postgres-store.mjs（本轮未实现）与 README。
 */
import { mkdirSync } from 'node:fs'
import { dirname } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { randomUUID } from 'node:crypto'

export const SESSION_STORE_KIND = 'sqlite'

const SCHEMA = `
CREATE TABLE IF NOT EXISTS runtime_sessions (
  session_id TEXT PRIMARY KEY,
  tenant_id  TEXT NOT NULL,
  user_id    TEXT NOT NULL,
  payload    TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_runtime_sessions_owner
  ON runtime_sessions (tenant_id, user_id, updated_at DESC);
`

export function createSqliteStore({ dbPath }) {
  mkdirSync(dirname(dbPath), { recursive: true })
  const db = new DatabaseSync(dbPath)
  db.exec('PRAGMA journal_mode = WAL;')
  db.exec('PRAGMA busy_timeout = 5000;')
  db.exec(SCHEMA)

  const upsert = db.prepare(`
    INSERT INTO runtime_sessions (session_id, tenant_id, user_id, payload, updated_at)
    VALUES (?, ?, ?, ?, ?)
    ON CONFLICT(session_id) DO UPDATE SET
      payload = excluded.payload,
      updated_at = excluded.updated_at
    WHERE runtime_sessions.tenant_id = excluded.tenant_id
      AND runtime_sessions.user_id = excluded.user_id
  `)
  const selectOne = db.prepare(
    'SELECT payload FROM runtime_sessions WHERE session_id = ? AND tenant_id = ? AND user_id = ?',
  )
  const selectList = db.prepare(
    'SELECT payload FROM runtime_sessions WHERE tenant_id = ? AND user_id = ? ORDER BY updated_at DESC LIMIT ?',
  )

  function sessionPath(tenantId, userId, sessionId) {
    // SQLite 后端没有文件路径，返回逻辑键，便于日志与测试定位
    return `sqlite://runtime_sessions/${tenantId}/${userId}/${sessionId}`
  }

  async function persist(session) {
    const payload = JSON.stringify(session)
    const updatedAt = String(session.updated_at || new Date().toISOString())
    const result = upsert.run(
      String(session.id),
      String(session.tenant_id),
      String(session.user_id || ''),
      payload,
      updatedAt,
    )
    if (result.changes === 0) {
      throw new Error(`会话 ${session.id} 已存在且属于其它租户或用户，拒绝覆盖`)
    }
    return sessionPath(session.tenant_id, session.user_id, session.id)
  }

  async function createSession({ tenantId, userId, title, agentKey }) {
    const sessionId = `ses_${randomUUID().replace(/-/g, '')}`
    const now = new Date().toISOString()
    const session = {
      id: sessionId,
      tenant_id: String(tenantId),
      user_id: String(userId || ''),
      title: String(title || '新对话').slice(0, 120),
      agent_key: String(agentKey || 'default'),
      status: 'active',
      created_at: now,
      updated_at: now,
      last_active_at: now,
      turns: 0,
      messages: [],
    }
    await persist(session)
    return session
  }

  async function loadSession({ tenantId, userId, sessionId }) {
    const row = selectOne.get(String(sessionId), String(tenantId), String(userId || ''))
    if (!row) return null
    try {
      return JSON.parse(row.payload)
    } catch {
      return null
    }
  }

  async function listSessions({ tenantId, userId, limit = 50 }) {
    const rows = selectList.all(String(tenantId), String(userId || ''), Number(limit) || 50)
    const sessions = []
    for (const row of rows) {
      try {
        sessions.push(JSON.parse(row.payload))
      } catch {
        // 损坏行跳过，不影响其它会话
      }
    }
    return sessions
  }

  return {
    kind: SESSION_STORE_KIND,
    sessionPath,
    createSession,
    persist,
    loadSession,
    listSessions,
    async close() {
      db.close()
    },
  }
}
