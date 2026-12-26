/**
 * 会话存储后端：PostgreSQL（多实例共享）。
 *
 * 与 sqlite 后端同契约，表结构也一致，便于迁移与对照：
 *   runtime_sessions(session_id PK, tenant_id, user_id, payload TEXT, updated_at)
 *
 * 为什么 payload 用 TEXT 而不是 JSONB：
 * 文件后端存的是字节等价的整份 JSON；用 TEXT 保持「读出来就是原样」，
 * 避免 JSONB 规范化键顺序、丢精度，导致三条后端之间出现「同一会话不同字节」。
 *
 * 两条硬约束与 sqlite 相同：
 *   1. 读取一律带 session_id + tenant_id + user_id；
 *   2. upsert 带租户/用户条件，撞车时宁可报错也不覆盖别人的行。
 *
 * 生产形态的两条额外要求（只有最小权限角色 + RLS 同时在线才会暴露）：
 *   3. 应用角色没有 schema 的 CREATE 权限，`CREATE TABLE IF NOT EXISTS` 仍会先做
 *      权限检查并报 permission denied。表已由迁移建好时必须放行，否则运行时起不来。
 *   4. `runtime_sessions` 也有 tenant_id，同样受 RLS 约束。运行时必须在每个事务里
 *      写入 `app.tenant_id`，否则自己的写入会被策略拒绝、读取恒为空。
 */
import { randomUUID } from 'node:crypto'

import pg from 'pg'

export const SESSION_STORE_KIND = 'postgres'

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

export function createPostgresStore({ connectionString, max = 4 }) {
  if (!connectionString) {
    throw new Error('SESSION_STORE=postgres 时必须配置 SESSION_PG_URL')
  }
  const pool = new pg.Pool({ connectionString, max })
  let schemaReady = null
  let schemaNote = ''

  function isInsufficientPrivilege(error) {
    // 42501 = insufficient_privilege；驱动层也可能只给 code 与 message
    return error?.code === '42501' || /permission denied for schema public/.test(error?.message || '')
  }

  async function ensureSchema() {
    schemaReady ??= (async () => {
      try {
        await pool.query(SCHEMA)
        return true
      } catch (error) {
        if (!isInsufficientPrivilege(error)) throw error
        // 最小权限角色不能建表：确认表已由迁移建好即可继续，否则给出可执行的提示
        const exists = await pool.query("select to_regclass('public.runtime_sessions') as reg")
        if (exists.rows?.[0]?.reg) {
          schemaNote = '应用角色无建表权限，沿用迁移创建的表'
          return true
        }
        throw new Error(
          '运行时无法创建 runtime_sessions，且该表不存在：请先以所有者身份执行迁移 ' +
            '（scripts/pg_rls_setup.py --migrate），再用最小权限角色启动运行时',
        )
      }
    })()
    return schemaReady
  }

  /**
   * 在事务内执行：写入 app.tenant_id（事务级，提交即失效）。
   * 与后端 app/core/db.py 的注入口径一致，因此两条链路看到的是同一套隔离语义。
   */
  async function withTenant(tenantId, fn) {
    const client = await pool.connect()
    try {
      await client.query('BEGIN')
      await client.query("select set_config('app.tenant_id', $1, true)", [String(tenantId || '')])
      const result = await fn(client)
      await client.query('COMMIT')
      return result
    } catch (error) {
      try {
        await client.query('ROLLBACK')
      } catch {
        // 回滚失败不掩盖原始错误
      }
      throw error
    } finally {
      client.release()
    }
  }

  function sessionPath(tenantId, userId, sessionId) {
    return `postgres://runtime_sessions/${tenantId}/${userId}/${sessionId}`
  }

  async function persist(session) {
    await ensureSchema()
    const result = await withTenant(session.tenant_id, (client) =>
      client.query(
        `INSERT INTO runtime_sessions (session_id, tenant_id, user_id, payload, updated_at)
         VALUES ($1, $2, $3, $4, $5)
         ON CONFLICT (session_id) DO UPDATE SET
           payload = EXCLUDED.payload,
           updated_at = EXCLUDED.updated_at
         WHERE runtime_sessions.tenant_id = EXCLUDED.tenant_id
           AND runtime_sessions.user_id = EXCLUDED.user_id
         RETURNING session_id`,
        [
          String(session.id),
          String(session.tenant_id),
          String(session.user_id || ''),
          JSON.stringify(session),
          String(session.updated_at || new Date().toISOString()),
        ],
      ),
    )
    if (result.rowCount === 0) {
      throw new Error(`会话 ${session.id} 已存在且属于其它租户或用户，拒绝覆盖`)
    }
    return sessionPath(session.tenant_id, session.user_id, session.id)
  }

  async function createSession({ tenantId, userId, title, agentKey }) {
    const now = new Date().toISOString()
    const session = {
      id: `ses_${randomUUID().replace(/-/g, '')}`,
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
    await ensureSchema()
    const result = await withTenant(tenantId, (client) =>
      client.query(
        'SELECT payload FROM runtime_sessions WHERE session_id = $1 AND tenant_id = $2 AND user_id = $3',
        [String(sessionId), String(tenantId), String(userId || '')],
      ),
    )
    if (result.rowCount === 0) return null
    try {
      return JSON.parse(result.rows[0].payload)
    } catch {
      return null
    }
  }

  async function listSessions({ tenantId, userId, limit = 50 }) {
    await ensureSchema()
    const result = await withTenant(tenantId, (client) =>
      client.query(
        `SELECT payload FROM runtime_sessions
         WHERE tenant_id = $1 AND user_id = $2
         ORDER BY updated_at DESC LIMIT $3`,
        [String(tenantId), String(userId || ''), Number(limit) || 50],
      ),
    )
    const sessions = []
    for (const row of result.rows) {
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
    get note() {
      return schemaNote
    },
    sessionPath,
    createSession,
    persist,
    loadSession,
    listSessions,
    async close() {
      await pool.end()
    },
  }
}
