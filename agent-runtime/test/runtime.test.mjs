/**
 * agent-runtime 自测：会话落盘隔离、NDJSON → DSH chunk 转换、多轮与取消。
 *
 * 用 node:test 运行：node --test test/runtime.test.mjs
 * 上游模型用本地 NDJSON 替身；DSH 内核、适配器、HTTP 路由全部真实运行。
 */
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { createServer as createNetServer } from 'node:net'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const runtimeRoot = join(here, '..')

const dataDir = await mkdtemp(join(tmpdir(), 'ruopu-runtime-test-'))
process.env.RUOPU_DATA_DIR = dataDir
process.env.INTERNAL_SERVICE_TOKEN = 'runtime-test-token'
process.env.MODEL_GATEWAY_URL = 'http://127.0.0.1:1'

const store = await import('../src/session-store.mjs')
const { GatewayLlmAdapter } = await import('../src/dsh/gateway-adapter.mjs')

/** 上游 NDJSON 替身：按固定脚本逐条写出事件。 */
function startNdjsonGateway({ delayMs = 0 } = {}) {
  const payloads = []
  const server = createServer(async (req, res) => {
    if (req.method !== 'POST' || !req.url.startsWith('/api/internal/model/stream')) {
      res.writeHead(404).end()
      return
    }
    let raw = ''
    for await (const chunk of req) raw += chunk
    const payload = raw ? JSON.parse(raw) : {}
    payloads.push(payload)
    const last = (payload.messages || []).at(-1)?.content || ''
    if (delayMs > 0) await new Promise((resolve) => setTimeout(resolve, delayMs))
    res.writeHead(200, { 'content-type': 'application/x-ndjson' })
    const events = [
      { type: 'start', channel: 'platform', model: 'mock-model' },
      { type: 'delta', content: `[ndjson] 收到 ${(payload.messages || []).length} 条` },
      { type: 'delta', content: `，末条 ${String(last).length} 字符` },
      { type: 'usage', prompt_tokens: 11, completion_tokens: 7 },
      { type: 'done', stub: false },
    ]
    for (const event of events) res.write(`${JSON.stringify(event)}\n`)
    res.end()
  })
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      resolve({ server, payloads, url: `http://127.0.0.1:${server.address().port}` })
    })
  })
}

function freePort() {
  return new Promise((resolve) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

async function waitFor(url, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { headers: { 'x-internal-token': 'runtime-test-token' } })
      if (response.ok) return response.json()
    } catch {
      /* 还没起来 */
    }
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error(`等待 ${url} 超时`)
}

// ---------------------------------------------------------------- 单元：会话隔离

test('会话落盘按 tenant/user 隔离，不跨租户可见', async () => {
  const a = await store.createSession({ tenantId: 'ten_a', userId: 'usr_1', title: 'A 的会话' })
  const b = await store.createSession({ tenantId: 'ten_b', userId: 'usr_1', title: 'B 的会话' })

  assert.match(store.sessionPath('ten_a', 'usr_1', a.id), /ten_a/)
  assert.match(store.sessionPath('ten_b', 'usr_1', b.id), /ten_b/)

  const aList = await store.listSessions({ tenantId: 'ten_a', userId: 'usr_1' })
  assert.equal(aList.length, 1)
  assert.equal(aList[0].id, a.id)

  const bList = await store.listSessions({ tenantId: 'ten_b', userId: 'usr_1' })
  assert.equal(bList.length, 1)
  assert.equal(bList[0].id, b.id)

  // 用 B 的租户去读 A 的会话必须拿不到
  const cross = await store.loadSession({ tenantId: 'ten_b', userId: 'usr_1', sessionId: a.id })
  assert.equal(cross, null)
})

// ---------------------------------------------------------------- 单元：NDJSON → chunk

test('NDJSON 事件被转换为 DSH 原生 chunk 序列', async () => {
  const gateway = await startNdjsonGateway()
  try {
    const adapter = new GatewayLlmAdapter({
      gatewayUrl: gateway.url,
      serviceToken: 'runtime-test-token',
      model: 'mock-model',
    })
    const chunks = []
    for await (const chunk of adapter.stream({
      provider: 'ruopu-gateway',
      model: 'mock-model',
      messages: [{ role: 'user', content: '你好' }],
      tenantId: 'ten_a',
      userId: 'usr_1',
      chatSessionId: 'chs_task_1',
    })) {
      chunks.push(chunk)
    }

    const types = chunks.map((chunk) => chunk.type)
    assert.equal(types[0], 'block-start')
    assert.ok(types.includes('text-delta'))
    assert.ok(types.includes('block-end'))
    assert.ok(types.includes('usage'))
    assert.equal(types.at(-1), 'finish')

    const text = chunks
      .filter((chunk) => chunk.type === 'text-delta')
      .map((chunk) => chunk.text)
      .join('')
    assert.match(text, /\[ndjson\] 收到 1 条/)
    assert.equal(gateway.payloads.at(-1).chat_session_id, 'chs_task_1')
  } finally {
    gateway.server.close()
  }
})

// ---------------------------------------------------------------- 集成：运行时进程

let runtimeProcess = null
let runtimeBase = ''
let gateway = null

before(async () => {
  gateway = await startNdjsonGateway({ delayMs: 1200 })
  const port = await freePort()
  runtimeBase = `http://127.0.0.1:${port}`
  runtimeProcess = spawn(process.execPath, [join(runtimeRoot, 'src', 'index.mjs')], {
    env: {
      ...process.env,
      RUNTIME_PORT: String(port),
      INTERNAL_SERVICE_TOKEN: 'runtime-test-token',
      MODEL_GATEWAY_URL: gateway.url,
      RUOPU_DATA_DIR: dataDir,
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  runtimeProcess.stdout.on('data', () => {})
  runtimeProcess.stderr.on('data', () => {})
  await waitFor(`${runtimeBase}/healthz`)
})

after(async () => {
  if (runtimeProcess && !runtimeProcess.killed) runtimeProcess.kill()
  if (gateway) gateway.server.close()
  await rm(dataDir, { recursive: true, force: true })
})

const auth = { 'x-internal-token': 'runtime-test-token', 'content-type': 'application/json' }

test('运行时健康检查报告真实 DSH 内核版本', async () => {
  const health = await (await fetch(`${runtimeBase}/healthz`, { headers: auth })).json()
  assert.equal(health.kernel, 'deepseek-harness')
  assert.match(String(health.dsh_version), /^0\.2\.2-rc\./)
})

test('多轮对话保留历史并累计 messages', async () => {
  const created = await (
    await fetch(`${runtimeBase}/sessions`, {
      method: 'POST',
      headers: auth,
      body: JSON.stringify({ tenant_id: 'ten_multi', user_id: 'usr_multi', title: '多轮' }),
    })
  ).json()

  const turn = async (content) =>
    (
      await fetch(`${runtimeBase}/sessions/${created.id}/turns`, {
        method: 'POST',
        headers: auth,
        body: JSON.stringify({
          tenant_id: 'ten_multi',
          user_id: 'usr_multi',
          content,
          stream: false,
          chat_session_id: 'chs_multi_task',
        }),
      })
    ).json()

  const first = await turn('第一轮')
  assert.match(first.reply, /\[ndjson\]/)
  assert.equal(first.session.message_count, 2)
  assert.equal(gateway.payloads.at(-1).chat_session_id, 'chs_multi_task')

  const second = await turn('第二轮')
  assert.equal(second.session.turns, 2)
  assert.equal(second.session.message_count, 4)
})

test('取消进行中的回合会中止该回合', async () => {
  const created = await (
    await fetch(`${runtimeBase}/sessions`, {
      method: 'POST',
      headers: auth,
      body: JSON.stringify({ tenant_id: 'ten_cancel', user_id: 'usr_cancel', title: '取消' }),
    })
  ).json()

  const turnPromise = fetch(`${runtimeBase}/sessions/${created.id}/turns`, {
    method: 'POST',
    headers: auth,
    body: JSON.stringify({
      tenant_id: 'ten_cancel',
      user_id: 'usr_cancel',
      content: '一个会被取消的回合',
      stream: true,
    }),
  })

  await new Promise((resolve) => setTimeout(resolve, 300))
  const cancelled = await (
    await fetch(`${runtimeBase}/sessions/${created.id}/cancel`, {
      method: 'POST',
      headers: auth,
      body: JSON.stringify({ tenant_id: 'ten_cancel', user_id: 'usr_cancel' }),
    })
  ).json()
  assert.equal(cancelled.cancelled, true)

  const streamed = await (await turnPromise).text()
  assert.match(streamed, /cancelled|error/)

  const loaded = await (
    await fetch(`${runtimeBase}/sessions/${created.id}?tenant_id=ten_cancel&user_id=usr_cancel`, {
      headers: auth,
    })
  ).json()
  assert.equal(loaded.messages.filter((item) => item.role === 'assistant').length, 0)
})
