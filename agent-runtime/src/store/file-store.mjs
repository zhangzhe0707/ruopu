/**
 * 会话存储后端：文件（默认）。
 *
 * 目录结构：<dataDir>/runtime/<tenantId>/<userId>/<sessionId>.json
 * 与改造前完全一致，因此既能直接读回既有会话，也不改变任何外部可见路径。
 * 所有读取都必须同时带 tenantId 与 userId：只按 sessionId 读取会在跨租户
 * 场景下读错人，本文件不提供这种入口。
 */
import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'

export const SESSION_STORE_KIND = 'file'

function safeSegment(value, fallback) {
  const text = String(value || '').trim()
  return /^[A-Za-z0-9_-]{1,64}$/.test(text) ? text : fallback
}

export function createFileStore({ root }) {
  function sessionPath(tenantId, userId, sessionId) {
    const tenant = safeSegment(tenantId, 'unknown-tenant')
    const user = safeSegment(userId, 'unknown-user')
    const session = safeSegment(sessionId, 'unknown-session')
    return join(root, tenant, user, `${session}.json`)
  }

  async function persist(session) {
    const path = sessionPath(session.tenant_id, session.user_id, session.id)
    await mkdir(join(path, '..'), { recursive: true })
    await writeFile(path, JSON.stringify(session, null, 2), 'utf8')
    return path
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
    const path = sessionPath(tenantId, userId, sessionId)
    try {
      const raw = await readFile(path, 'utf8')
      return JSON.parse(raw)
    } catch {
      return null
    }
  }

  async function listSessions({ tenantId, userId, limit = 50 }) {
    const tenant = safeSegment(tenantId, 'unknown-tenant')
    const user = safeSegment(userId, 'unknown-user')
    const dir = join(root, tenant, user)
    let entries = []
    try {
      entries = await readdir(dir)
    } catch {
      return []
    }
    const sessions = []
    for (const entry of entries) {
      if (!entry.endsWith('.json')) continue
      try {
        const raw = await readFile(join(dir, entry), 'utf8')
        sessions.push(JSON.parse(raw))
      } catch {
        // 损坏文件跳过，不影响其它会话
      }
    }
    return sessions
      .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)))
      .slice(0, limit)
  }

  return {
    kind: SESSION_STORE_KIND,
    sessionPath,
    createSession,
    persist,
    loadSession,
    listSessions,
    async close() {},
  }
}
