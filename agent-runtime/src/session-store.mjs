/**
 * 会话存储门面：按 SESSION_STORE=file|sqlite|postgres 选择后端，对外 API 保持不变。
 *
 * 契约（两个后端都必须满足）：
 *   createSession({ tenantId, userId, title, agentKey }) -> session
 *   persist(session)                                     -> 写入（全量覆盖语义）
 *   loadSession({ tenantId, userId, sessionId })         -> session | null
 *   listSessions({ tenantId, userId, limit })            -> session[]
 *   sessionPath(tenantId, userId, sessionId)             -> 定位串（file 为路径，sqlite 为逻辑键）
 *
 * 两条约束：
 *   1. 读取必须同时带 tenantId 与 userId，**不提供只按 sessionId 读取的入口**；
 *   2. file 后端保持既有 <dataDir>/runtime/<tenant>/<user>/<session>.json 布局，
 *      因此升级后能直接读回已有会话，无需迁移也能继续用。
 *
 * 多实例共享：file 与 sqlite 都只适合单机（同一台机器的不同进程尚可，跨机器不行）。
 * 跨机器/多副本用 postgres 后端（src/store/postgres-store.mjs），配置 SESSION_PG_URL。
 */
import { join } from 'node:path'

import { config } from './config.mjs'
import { createFileStore } from './store/file-store.mjs'
import { createPostgresStore } from './store/postgres-store.mjs'
import { createSqliteStore } from './store/sqlite-store.mjs'

export const SESSION_STORES = ['file', 'sqlite', 'postgres']

function buildStore(settings) {
  const kind = String(settings.sessionStore || 'file').toLowerCase()
  if (kind === 'sqlite') {
    return createSqliteStore({ dbPath: join(config.dataDir, 'runtime', 'sessions.db') })
  }
  if (kind === 'postgres') {
    return createPostgresStore({ connectionString: settings.sessionPgUrl })
  }
  if (kind !== 'file') {
    throw new Error(`未知的 SESSION_STORE=${kind}，只支持 ${SESSION_STORES.join(' / ')}`)
  }
  return createFileStore({ root: join(config.dataDir, 'runtime') })
}

const backend = buildStore(config)

export const sessionStoreKind = backend.kind

export function sessionPath(tenantId, userId, sessionId) {
  return backend.sessionPath(tenantId, userId, sessionId)
}

export function createSession(input) {
  return backend.createSession(input)
}

export function persist(session) {
  return backend.persist(session)
}

export function loadSession(input) {
  return backend.loadSession(input)
}

/** 返回摘要而非整份会话，供列表接口使用。 */
export async function listSessions({ tenantId, userId, limit = 50 }) {
  const rows = await backend.listSessions({ tenantId, userId, limit })
  return rows.map(summarize)
}

export function summarize(session) {
  return {
    id: session.id,
    title: session.title,
    agent_key: session.agent_key,
    status: session.status,
    turns: session.turns,
    created_at: session.created_at,
    updated_at: session.updated_at,
    last_active_at: session.last_active_at,
    message_count: session.messages?.length ?? 0,
  }
}

export function closeSessionStore() {
  return backend.close()
}
