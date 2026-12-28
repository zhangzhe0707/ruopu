/**
 * 运行时 HTTP 接口：
 *   GET    /healthz                  内核、版本与各租户运行时状态
 *   POST   /sessions                 创建会话
 *   GET    /sessions                 列出会话
 *   GET    /sessions/:id             读取会话
 *   POST   /sessions/:id/turns       跑一轮（SSE 或 JSON）
 *   POST   /sessions/:id/cancel      取消进行中的回合
 *   POST   /sessions/:id/close       关闭会话
 *   POST   /admin/reap               回收空闲会话
 *
 * 会话与回合路由一律先按 tenant_id 解析所属租户的运行时。会话文件本身按
 * <tenant>/<user>/<session> 分路径存储，因此跨租户读取天然落空并返回 404，
 * 不用 403，避免向调用方暴露「该会话确实存在」。
 */
import { collectVersions } from './versions.mjs'
import { config } from './config.mjs'
import { runTurn } from './agent-loop.mjs'
import { createHeartbeat } from './heartbeat.mjs'
import { createTurnGuard } from './guards.mjs'
import { createSession, listSessions, loadSession, persist, summarize } from './session-store.mjs'
import { openSse, readJson, sendError, sendJson } from './http-util.mjs'

const STARTED_AT = Date.now()

function authorized(req) {
  if (!config.serviceToken) return false
  const token = req.headers['x-internal-token']
  return typeof token === 'string' && token === config.serviceToken
}

function touch(entry, sessionId) {
  entry.lastActive.set(sessionId, Date.now())
}

function tenantOf(body, url) {
  return String(body?.tenant_id || url?.searchParams.get('tenant_id') || '')
}

export function createRuntime({ manager, versions }) {
  async function health(req, res) {
    const { core } = await collectVersions()
    const stats = manager.stats()
    sendJson(res, 200, {
      // 既有字段，语义不变
      status: 'ok',
      kernel: 'deepseek-harness',
      kernel_version: core,
      dsh_version: versions?.['@deepseek-ai/dsh'] ?? core,
      node: process.version,
      provider: config.provider,
      model: config.model,
      embedding: 'via platform gateway',
      uptime_seconds: Math.round((Date.now() - STARTED_AT) / 1000),
      active_turns: stats.active_turns,
      idle_timeout_ms: config.idleMs,
      // 本轮新增：租户运行时池的规模与分布
      max_tenants: stats.max,
      runtimes: stats.count,
      runtime_created: stats.created,
      runtime_evicted: stats.evicted,
      over_capacity: stats.over_capacity,
      heap_used_mb: stats.heap_used_mb,
      tenants: stats.tenants,
    })
  }

  async function createSessionRoute(req, res) {
    const body = await readJson(req)
    if (!body.tenant_id) return sendError(res, 400, '缺少 tenant_id', 'bad_request')
    const tenantId = String(body.tenant_id)
    // 先按租户取运行时：新会话意味着后续要有回合，提前把所属运行时准备好
    const entry = manager.acquire(tenantId)
    const session = await createSession({
      tenantId,
      userId: body.user_id || '',
      title: body.title,
      agentKey: body.agent_key,
    })
    touch(entry, session.id)
    sendJson(res, 201, session)
  }

  async function listSessionsRoute(req, res, params, url) {
    const tenantId = url.searchParams.get('tenant_id')
    const userId = url.searchParams.get('user_id') || ''
    if (!tenantId) return sendError(res, 400, '缺少 tenant_id', 'bad_request')
    manager.resolve(tenantId)
    const rows = await listSessions({ tenantId, userId })
    sendJson(res, 200, rows)
  }

  async function getSessionRoute(req, res, params, url) {
    const tenantId = url.searchParams.get('tenant_id') || ''
    manager.resolve(tenantId)
    const session = await loadSession({
      tenantId,
      userId: url.searchParams.get('user_id') || '',
      sessionId: params.id,
    })
    if (!session) return sendError(res, 404, '会话不存在', 'not_found')
    sendJson(res, 200, session)
  }

  async function turnRoute(req, res, params, url) {
    const body = await readJson(req)
    const tenantId = tenantOf(body, url)
    const userId = body.user_id || url.searchParams.get('user_id') || ''
    if (!tenantId) return sendError(res, 404, '会话不存在', 'not_found')

    // 先按租户取运行时（不存在则懒创建），再用该租户自己的存储路径读会话
    const entry = manager.acquire(tenantId)
    const session = await loadSession({ tenantId, userId, sessionId: params.id })
    if (!session) return sendError(res, 404, '会话不存在', 'not_found')
    if (session.status === 'closed') return sendError(res, 409, '会话已关闭', 'session_closed')
    if (!body.content || !String(body.content).trim()) {
      return sendError(res, 400, 'content 不能为空', 'bad_request')
    }
    // 每租户并发闸门：先于会话互斥判断，超限时给出当前占用，便于调用方退避
    if (entry.activeTurns >= config.tenantMaxConcurrency) {
      return sendJson(res, 429, {
        error: {
          code: 'tenant_busy',
          message: `该租户并发回合已达上限（${config.tenantMaxConcurrency}），请稍后重试`,
          detail: { active: entry.activeTurns, limit: config.tenantMaxConcurrency },
        },
        turn_id: String(body.turn_id || ''),
      })
    }
    if (entry.inFlight.has(session.id)) return sendError(res, 409, '该会话已有回合在执行', 'busy')

    const controller = new AbortController()
    // 超时与输出超限都走同一个 abort 通道，但保留原因以便分别回不同状态码
    const guard = createTurnGuard({
      timeoutMs: config.turnTimeoutMs,
      maxOutputBytes: config.turnMaxOutputBytes,
      onAbort: () => controller.abort(),
    })
    entry.inFlight.set(session.id, controller)
    entry.activeTurns += 1
    entry.turnsTotal += 1
    touch(entry, session.id)

    const wantsStream = body.stream !== false
    const sse = wantsStream ? openSse(res) : null
    let finished = false
    // 回合权威 ID 由后端生成并传入；运行时不自己造，保证两侧说的是同一轮
    const turnId = String(body.turn_id || '')
    const chatSessionId = String(body.chat_session_id || '')
    const heartbeat = createHeartbeat({
      turnId,
      tenantId,
      baseUrl: config.gatewayUrl,
      serviceToken: config.serviceToken,
      intervalMs: config.heartbeatMs,
    })

    try {
      if (sse) {
        sse.event('start', { session_id: session.id, turn_id: turnId, provider: config.provider, model: config.model })
      }
      heartbeat.pulse()

      session.messages.push({ role: 'user', content: String(body.content), at: new Date().toISOString() })
      const result = await runTurn({
        llm: entry.llm,
        session,
        input: String(body.content),
        chatSessionId,
        signal: controller.signal,
        onDelta: (text) => {
          if (sse) sse.event('delta', { content: text })
          // 每个 delta 批次按时间节流刷新心跳
          heartbeat.pulse()
          guard.addOutput(text)
        },
      })
      finished = true

      // 输出超限：连接断开、由后端记为 failed 并审计，运行时不留任何"完成"痕迹
      if (guard.reason === 'output_limit') {
        session.updated_at = new Date().toISOString()
        await persist(session)
        const detail = {
          code: 'output_limit_exceeded',
          message: `单回合输出超过 ${config.turnMaxOutputBytes} 字节上限，已中止`,
          detail: { bytes: guard.outputBytes, limit: config.turnMaxOutputBytes },
        }
        if (sse) {
          sse.event('error', { turn_id: turnId, ...detail })
          sse.close()
        } else {
          sendJson(res, 502, { error: detail, turn_id: turnId })
        }
        return
      }

      // 取消：回合被中止时既不计入轮次，也不写入一条空回复，避免污染转录
      if (controller.signal.aborted || result.finishReason?.kind === 'aborted') {
        session.updated_at = new Date().toISOString()
        session.last_active_at = session.updated_at
        await persist(session)
        const timedOut = guard.reason === 'timeout'
        const message = timedOut
          ? `回合超过 ${config.turnTimeoutMs} 毫秒上限被中止`
          : '回合已取消'
        if (sse) {
          sse.event('cancelled', {
            session_id: session.id,
            turn_id: turnId,
            reason: timedOut ? 'timeout' : 'cancelled',
            message,
          })
          sse.close()
        } else {
          if (timedOut) {
            sendJson(res, 504, {
              error: { code: 'turn_timeout', message, detail: { timeout_ms: config.turnTimeoutMs } },
              turn_id: turnId,
            })
          } else {
            sendJson(res, 200, { cancelled: true, turn_id: turnId, reply: '', session: summarize(session) })
          }
        }
        return
      }

      session.messages.push({ role: 'assistant', content: result.reply, at: new Date().toISOString() })
      session.turns += 1
      session.updated_at = new Date().toISOString()
      session.last_active_at = session.updated_at
      await persist(session)

      if (sse) {
        sse.event('usage', result.usage)
        sse.event('done', {
          session_id: session.id,
          turn_id: turnId,
          finish_reason: result.finishReason,
          latency_ms: result.latencyMs,
          reply: result.reply,
        })
        sse.close()
      } else {
        sendJson(res, 200, { reply: result.reply, usage: result.usage, turn_id: turnId, session: summarize(session) })
      }
    } catch (error) {
      if (sse) {
        const aborted = controller.signal.aborted
        sse.event(aborted ? 'cancelled' : 'error', {
          turn_id: turnId,
          message: aborted ? '回合已取消' : String(error.message || error),
        })
        sse.close()
      } else {
        sendJson(res, controller.signal.aborted ? 499 : 502, {
          error: {
            code: controller.signal.aborted ? 'cancelled' : 'runtime_error',
            message: String(error.message || error),
          },
          turn_id: turnId,
        })
      }
    } finally {
      guard.stop()
      heartbeat.stop()
      entry.inFlight.delete(session.id)
      entry.activeTurns = Math.max(0, entry.activeTurns - 1)
      touch(entry, session.id)
      if (!finished && !res.writableEnded) {
        // 已由上面分支关闭
      }
    }
  }

  async function cancelRoute(req, res, params, url) {
    const body = await readJson(req).catch(() => ({}))
    const tenantId = tenantOf(body, url)
    const entry = tenantId ? manager.resolve(tenantId) : manager.findBySession(params.id)
    const controller = entry?.inFlight.get(params.id)
    if (!controller) return sendJson(res, 200, { cancelled: false, reason: '没有进行中的回合' })
    controller.abort()
    sendJson(res, 200, { cancelled: true })
  }

  async function closeRoute(req, res, params, url) {
    const body = await readJson(req).catch(() => ({}))
    const tenantId = tenantOf(body, url)
    const entry = manager.resolve(tenantId)
    const session = await loadSession({
      tenantId,
      userId: body.user_id || url.searchParams.get('user_id') || '',
      sessionId: params.id,
    })
    if (!session) return sendError(res, 404, '会话不存在', 'not_found')
    session.status = 'closed'
    session.updated_at = new Date().toISOString()
    await persist(session)
    entry?.inFlight.get(params.id)?.abort()
    entry?.lastActive.delete(params.id)
    sendJson(res, 200, { closed: true, id: session.id })
  }

  async function reapRoute(req, res) {
    const body = await readJson(req).catch(() => ({}))
    const threshold = Number(body.idle_ms || config.idleMs)
    const { reaped, tracked } = manager.reap(threshold)
    sendJson(res, 200, {
      reaped,
      threshold_ms: threshold,
      tracked,
      active_turns: manager.stats().active_turns,
    })
  }

  const routes = [
    { method: 'GET', pattern: /^\/healthz$/, handler: health },
    { method: 'POST', pattern: /^\/sessions$/, handler: createSessionRoute },
    { method: 'GET', pattern: /^\/sessions$/, handler: listSessionsRoute },
    { method: 'GET', pattern: /^\/sessions\/([^/]+)$/, handler: getSessionRoute },
    { method: 'POST', pattern: /^\/sessions\/([^/]+)\/turns$/, handler: turnRoute },
    { method: 'POST', pattern: /^\/sessions\/([^/]+)\/cancel$/, handler: cancelRoute },
    { method: 'POST', pattern: /^\/sessions\/([^/]+)\/close$/, handler: closeRoute },
    { method: 'POST', pattern: /^\/admin\/reap$/, handler: reapRoute },
  ]

  return {
    authorized,
    async handle(req, res) {
      const url = new URL(req.url || '/', `http://${req.headers.host || '127.0.0.1'}`)
      const path = url.pathname
      if (!authorized(req)) {
        return sendError(res, 401, '缺少或错误的服务令牌（X-Internal-Token）', 'unauthorized')
      }
      for (const route of routes) {
        if (route.method !== req.method) continue
        const match = route.pattern.exec(path)
        if (!match) continue
        const params = { id: match[1] }
        try {
          await route.handler(req, res, params, url)
        } catch (error) {
          if (!res.writableEnded) sendError(res, 500, String(error.message || error))
        }
        return
      }
      sendError(res, 404, `未找到路由 ${req.method} ${path}`, 'not_found')
    },
  }
}
