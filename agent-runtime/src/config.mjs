/**
 * 运行时配置。密钥永远不落在本服务里：本服务只持有内部服务令牌，
 * 上游模型密钥由平台模型网关解析。
 */
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
export const runtimeRoot = join(here, '..')

function int(value, fallback) {
  const parsed = Number.parseInt(String(value ?? ''), 10)
  return Number.isFinite(parsed) ? parsed : fallback
}

export const config = {
  host: process.env.RUNTIME_HOST || '127.0.0.1',
  port: int(process.env.RUNTIME_PORT, 8090),
  serviceToken: process.env.INTERNAL_SERVICE_TOKEN || '',
  gatewayUrl: (process.env.MODEL_GATEWAY_URL || 'http://127.0.0.1:8080').replace(/\/+$/, ''),
  provider: process.env.DSH_PROVIDER || 'ruopu-gateway',
  model: process.env.DSH_MODEL || 'ruopu-default',
  dataDir: resolve(process.env.RUOPU_DATA_DIR || join(runtimeRoot, 'data')),
  idleMs: int(process.env.SESSION_IDLE_MS, 30 * 60 * 1000),
  maxHistoryMessages: int(process.env.MAX_HISTORY_MESSAGES, 40),
  maxTenants: int(process.env.RUNTIME_MAX_TENANTS, 8),
  sessionStore: process.env.SESSION_STORE || 'file',
  // 仅 SESSION_STORE=postgres 时使用：多实例共享会话的数据库连接串
  sessionPgUrl: process.env.SESSION_PG_URL || '',
  heartbeatMs: int(process.env.TURN_HEARTBEAT_MS, 2000),
  tenantMaxConcurrency: int(process.env.TENANT_MAX_CONCURRENCY, 2),
  turnTimeoutMs: int(process.env.TURN_TIMEOUT_MS, 90 * 1000),
  turnMaxOutputBytes: int(process.env.TURN_MAX_OUTPUT_BYTES, 4 * 1024 * 1024),
  systemPrompt:
    process.env.AGENT_SYSTEM_PROMPT ||
    '你是 Ruopu 企业 Agent。回答简洁、可执行；不确定时直接说明，不要编造事实。',
}

export const sessionsRoot = join(config.dataDir, 'runtime')
