/**
 * 单实例公平性验收：租户并发闸门（429）、单回合硬超时（504 / SSE cancelled）、
 * 输出上限（502），以及跨租户互不影响。
 *
 * 运行：node --test test/fairness.test.mjs
 */
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { createServer as createNetServer } from 'node:net'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const runtimeRoot = join(here, '..')
const dataDir = await mkdtemp(join(tmpdir(), 'ruopu-fairness-'))
const TOKEN = 'fairness-token'
const TIMEOUT_MS = 1200
const MAX_BYTES = 200

process.env.RUOPU_DATA_DIR = dataDir
process.env.INTERNAL_SERVICE_TOKEN = TOKEN
process.env.MODEL_GATEWAY_URL = 'http://127.0.0.1:1'

function freePort() {
  return new Promise((resolve) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

/** 按用户输入内容决定行为：slow=慢回包，flood=大量增量，其余立即回。 */
function startGateway() {
  const server = createServer(async (req, res) => {
    if (req.method !== 'POST' || !req.url.startsWith('/api/internal/model/stream')) {
      res.writeHead(404).end()
      return
    }
    let raw = ''
    for await (const chunk of req) raw += chunk
    let last = ''
    try {
      const payload = JSON.parse(raw || '{}')
      last = String((payload.messages || []).at(-1)?.content || '')
    } catch {
      /* 忽略解析失败，按普通请求处理 */
    }

    const write = (event) => {
      try {
        res.write(`${JSON.stringify(event)}\n`)
      } catch {
        /* 客户端可能已断开（超时/超限），忽略写入失败 */
      }
    }

    if (last.includes('slow')) {
      await new Promise((resolve) => setTimeout(resolve, 3000))
    }
    res.writeHead(200, { 'content-type': 'application/x-ndjson' })
    write({ type: 'start', channel: 'platform', model: 'mock-model' })
    if (last.includes('flood')) {
      // 每次 200 字节，远超 MAX_BYTES，用于触发输出上限
      for (let index = 0; index < 40; index += 1) write({ type: 'delta', content: 'x'.repeat(200) })
    } else {
      write({ type: 'delta', content: '[fairness] 正常回包' })
    }
    write({ type: 'usage', prompt_tokens: 5, completion_tokens: 3 })
    write({ type: 'done', stub: false })
    try {
      res.end()
    } catch {
      /* 同上 */
    }
  })
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve({ server, url: `http://127.0.0.1:${server.address().port}` }))
  })
}

async function waitReady(url, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { headers: { 'x-internal-token': TOKEN } })
      if (response.ok) return await response.json()
    } catch {
      /* 还没起来 */
    }
    await new Promise((resolve) => setTimeout(resolve, 150))
  }
  throw new Error(`等待 ${url} 超时`)
}

let gateway = null
let runtime = null
let base = ''
const auth = { 'x-internal-token': TOKEN, 'content-type': 'application/json' }

before(async () => {
  gateway = await startGateway()
  const port = await freePort()
  base = `http://127.0.0.1:${port}`
  runtime = spawn(process.execPath, [join(runtimeRoot, 'src', 'index.mjs')], {
    env: {
      ...process.env,
      RUNTIME_PORT: String(port),
      INTERNAL_SERVICE_TOKEN: TOKEN,
      MODEL_GATEWAY_URL: gateway.url,
      RUOPU_DATA_DIR: dataDir,
      TENANT_MAX_CONCURRENCY: '1',
      TURN_TIMEOUT_MS: String(TIMEOUT_MS),
      TURN_MAX_OUTPUT_BYTES: String(MAX_BYTES),
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  runtime.stdout.on('data', () => {})
  runtime.stderr.on('data', () => {})
  await waitReady(`${base}/healthz`)
})

/**
 * 等子进程真正退出（最多 timeoutMs）。
 * Windows 上 SIGKILL 只投递信号，进程退出与句柄释放是异步的；不等就删目录可能撞 EBUSY。
 */
function waitExit(child, timeoutMs = 5000) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return Promise.resolve()
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, timeoutMs)
    child.once('exit', () => {
      clearTimeout(timer)
      resolve()
    })
  })
}

after(async () => {
  if (runtime && !runtime.killed) runtime.kill('SIGKILL')
  if (gateway) gateway.server.close()
  await waitExit(runtime)
  await rm(dataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 })
})

async function newSession(tenantId) {
  const response = await fetch(`${base}/sessions`, {
    method: 'POST',
    headers: auth,
    body: JSON.stringify({ tenant_id: tenantId, user_id: 'usr_1', title: '公平性' }),
  })
  const raw = await response.text()
  assert.equal(response.status, 201, raw)
  return JSON.parse(raw)
}

function turn(tenantId, sessionId, content, { stream = false, turnId = '' } = {}) {
  return fetch(`${base}/sessions/${sessionId}/turns`, {
    method: 'POST',
    headers: auth,
    body: JSON.stringify({ tenant_id: tenantId, user_id: 'usr_1', content, stream, turn_id: turnId }),
  })
}

async function activeTurns() {
  const health = await (await fetch(`${base}/healthz`, { headers: auth })).json()
  return health.active_turns
}

test('同一租户超过并发上限返回 429，并给出当前占用', async () => {
  const first = await newSession('ten_gate')
  const second = await newSession('ten_gate')

  const running = turn('ten_gate', first.id, 'slow 请慢一点')
  await new Promise((resolve) => setTimeout(resolve, 250))

  const rejected = await turn('ten_gate', second.id, '第二个回合')
  assert.equal(rejected.status, 429)
  const body = await rejected.json()
  assert.equal(body.error.code, 'tenant_busy')
  assert.match(body.error.message, /并发/)
  assert.equal(body.error.detail.active, 1)
  assert.equal(body.error.detail.limit, 1)

  await running.catch(() => {})
  // 等第一个回合被超时终止，避免影响后续用例
  const deadline = Date.now() + 5000
  while (Date.now() < deadline && (await activeTurns()) > 0) {
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
})

test('一个租户被限流时，另一个租户仍可正常执行', async () => {
  const busy = await newSession('ten_busy')
  const other = await newSession('ten_other')

  const blocking = turn('ten_busy', busy.id, 'slow 占住并发')
  await new Promise((resolve) => setTimeout(resolve, 250))

  const ok = await turn('ten_other', other.id, '另一个租户的回合')
  assert.equal(ok.status, 200)
  const payload = await ok.json()
  assert.match(payload.reply, /\[fairness\]/)

  await blocking.catch(() => {})
  const deadline = Date.now() + 5000
  while (Date.now() < deadline && (await activeTurns()) > 0) {
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
})

test('单回合超时返回 504 turn_timeout，且不留下进行中的回合', async () => {
  const session = await newSession('ten_timeout')
  const response = await turn('ten_timeout', session.id, 'slow 会超时的一轮', { turnId: 'trn_probe_timeout' })
  assert.equal(response.status, 504)
  const body = await response.json()
  assert.equal(body.error.code, 'turn_timeout')
  assert.equal(body.turn_id, 'trn_probe_timeout', '运行时必须原样回显后端给的 turn_id')

  assert.equal(await activeTurns(), 0, '超时后不得残留 active_turns')

  // 超时释放后同租户可以继续用
  const again = await turn('ten_timeout', session.id, '重试一轮')
  assert.equal(again.status, 200, await again.text())
})

test('SSE 模式下超时发出 cancelled 事件并标注 timeout', async () => {
  const session = await newSession('ten_sse')
  const response = await turn('ten_sse', session.id, 'slow 流式超时', { stream: true })
  const text = await response.text()
  assert.match(text, /event: cancelled/)
  assert.match(text, /timeout/)
  assert.equal(await activeTurns(), 0)
})

test('输出超过字节上限返回 502 output_limit_exceeded 并释放并发', async () => {
  const session = await newSession('ten_flood')
  const response = await turn('ten_flood', session.id, 'flood 大量输出')
  assert.equal(response.status, 502)
  const body = await response.json()
  assert.equal(body.error.code, 'output_limit_exceeded')
  assert.ok(body.error.detail.bytes > MAX_BYTES)
  assert.equal(await activeTurns(), 0)

  const again = await turn('ten_flood', session.id, '收尾一轮')
  assert.equal(again.status, 200)
})
