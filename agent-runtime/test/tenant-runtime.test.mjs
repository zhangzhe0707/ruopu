/**
 * 按租户运行时验收：实例隔离、复用、LRU 回收不删会话、跨租户 404、healthz 新字段。
 *
 * 分两段：
 *   1) 单元段：直接对 RuntimeManager 断言实例隔离与回收策略
 *   2) 集成段：起真实 runtime 进程（真实 DSH 内核 + 真实落盘），用 HTTP 断言路由行为
 *
 * 运行：node --test test/tenant-runtime.test.mjs
 */
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { createServer as createNetServer } from 'node:net'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const runtimeRoot = join(here, '..')
const dataDir = await mkdtemp(join(tmpdir(), 'ruopu-tenant-runtime-'))
const TOKEN = 'tenant-runtime-token'

process.env.RUOPU_DATA_DIR = dataDir
process.env.INTERNAL_SERVICE_TOKEN = TOKEN
process.env.MODEL_GATEWAY_URL = 'http://127.0.0.1:1'

const { RuntimeManager } = await import('../src/runtime-manager.mjs')

function freePort() {
  return new Promise((resolve) => {
    const server = createNetServer()
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

function startNdjsonGateway() {
  const server = createServer(async (req, res) => {
    if (req.method !== 'POST' || !req.url.startsWith('/api/internal/model/stream')) {
      res.writeHead(404).end()
      return
    }
    for await (const _ of req) { /* 读掉请求体 */ }
    res.writeHead(200, { 'content-type': 'application/x-ndjson' })
    for (const event of [
      { type: 'start', channel: 'platform', model: 'mock-model' },
      { type: 'delta', content: '[tenant] 回包' },
      { type: 'usage', prompt_tokens: 5, completion_tokens: 3 },
      { type: 'done', stub: false },
    ]) {
      res.write(`${JSON.stringify(event)}\n`)
    }
    res.end()
  })
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      resolve({ server, url: `http://127.0.0.1:${server.address().port}` })
    })
  })
}

async function waitFor(url, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { headers: { 'x-internal-token': TOKEN } })
      if (response.ok) return response.json()
    } catch {
      /* 还没起来 */
    }
    await new Promise((resolve) => setTimeout(resolve, 150))
  }
  throw new Error(`等待 ${url} 超时`)
}

// ------------------------------------------------------------ 单元段：实例隔离与回收

test('不同租户拿到彼此独立的 Context 与 LlmRuntime，同租户复用同一实例', async () => {
  const manager = new RuntimeManager({ max: 8 })
  try {
    const a = manager.acquire('ten_a')
    const b = manager.acquire('ten_b')
    const aAgain = manager.acquire('ten_a')

    assert.notEqual(a.ctx, b.ctx, '两个租户必须使用不同的 cordis Context')
    assert.notEqual(a.llm, b.llm, '两个租户必须使用不同的 LlmRuntime')
    assert.notEqual(a.adapter, b.adapter, '每个租户应有独立的模型适配器实例')
    assert.equal(aAgain.llm, a.llm, '同租户必须复用同一个运行时')
    assert.equal(manager.stats().count, 2)
    assert.equal(manager.stats().created, 2)
  } finally {
    await manager.disposeAll()
  }
})

test('超过上限时回收最久未用的空闲运行时，忙碌的运行时不被回收', async () => {
  const manager = new RuntimeManager({ max: 2 })
  try {
    const a = manager.acquire('ten_old')
    // 抬升 b 的最近使用时间，让 ten_old 成为最久未用
    await new Promise((resolve) => setTimeout(resolve, 5))
    manager.acquire('ten_new')

    // 让 ten_old 处于忙碌：不应被回收
    a.activeTurns = 1
    await new Promise((resolve) => setTimeout(resolve, 5))
    manager.acquire('ten_third')

    const stats = manager.stats()
    assert.equal(stats.evicted, 1, '应恰好回收一个运行时')
    assert.ok(manager.resolve('ten_old'), '有进行中回合的运行时不能被回收')
    assert.equal(manager.resolve('ten_new'), null, '空闲且最久未用的运行时被回收')
    assert.ok(manager.resolve('ten_third'))
    assert.equal(stats.max, 2)
  } finally {
    await manager.disposeAll()
  }
})

test('全部运行时都忙碌时允许短暂超出上限，并如实上报 over_capacity', async () => {
  const manager = new RuntimeManager({ max: 1 })
  try {
    manager.acquire('ten_busy').activeTurns = 1
    manager.acquire('ten_late')
    const stats = manager.stats()
    assert.equal(stats.count, 2)
    assert.equal(stats.over_capacity, true)
    assert.equal(stats.evicted, 0, '不误杀有进行中回合的运行时')
  } finally {
    await manager.disposeAll()
  }
})

// ------------------------------------------------------------ 集成段：真实进程

let gateway = null
let runtimeProcess = null
let base = ''
const auth = { 'x-internal-token': TOKEN, 'content-type': 'application/json' }

before(async () => {
  gateway = await startNdjsonGateway()
  const port = await freePort()
  base = `http://127.0.0.1:${port}`
  runtimeProcess = spawn(process.execPath, [join(runtimeRoot, 'src', 'index.mjs')], {
    env: {
      ...process.env,
      RUNTIME_PORT: String(port),
      INTERNAL_SERVICE_TOKEN: TOKEN,
      MODEL_GATEWAY_URL: gateway.url,
      RUOPU_DATA_DIR: dataDir,
      RUNTIME_MAX_TENANTS: '2',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  runtimeProcess.stdout.on('data', () => {})
  runtimeProcess.stderr.on('data', () => {})
  await waitFor(`${base}/healthz`)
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
  if (runtimeProcess && !runtimeProcess.killed) runtimeProcess.kill('SIGKILL')
  if (gateway) gateway.server.close()
  await waitExit(runtimeProcess)
  await rm(dataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 })
})

async function newSession(tenantId, title = '租户会话') {
  const response = await fetch(`${base}/sessions`, {
    method: 'POST',
    headers: auth,
    body: JSON.stringify({ tenant_id: tenantId, user_id: 'usr_1', title }),
  })
  // 先读一次文本再解析：assert 的提示参数是立即求值的，直接写 response.text() 会把 body 消耗掉
  const raw = await response.text()
  assert.equal(response.status, 201, raw)
  return JSON.parse(raw)
}

async function runTurn(tenantId, sessionId, content) {
  const response = await fetch(`${base}/sessions/${sessionId}/turns`, {
    method: 'POST',
    headers: auth,
    body: JSON.stringify({ tenant_id: tenantId, user_id: 'usr_1', content, stream: false }),
  })
  return { status: response.status, body: await response.json() }
}

test('healthz 保留原有字段并新增运行时池字段', async () => {
  const health = await (await fetch(`${base}/healthz`, { headers: auth })).json()
  for (const key of ['status', 'kernel', 'kernel_version', 'dsh_version', 'node', 'provider', 'model', 'uptime_seconds', 'active_turns', 'idle_timeout_ms']) {
    assert.ok(key in health, `原有字段 ${key} 不能丢`)
  }
  assert.equal(health.kernel, 'deepseek-harness')
  assert.equal(health.max_tenants, 2)
  assert.equal(typeof health.runtimes, 'number')
  assert.equal(typeof health.heap_used_mb, 'number')
  assert.ok(Array.isArray(health.tenants))
})

test('同租户多轮复用同一运行时，healthz 按租户统计回合数', async () => {
  const session = await newSession('ten_reuse')
  const first = await runTurn('ten_reuse', session.id, '第一轮')
  assert.equal(first.status, 200, JSON.stringify(first.body))
  assert.match(first.body.reply, /\[tenant\]/)
  const second = await runTurn('ten_reuse', session.id, '第二轮')
  assert.equal(second.status, 200)
  assert.equal(second.body.session.turns, 2)

  const health = await (await fetch(`${base}/healthz`, { headers: auth })).json()
  const row = health.tenants.find((item) => item.tenant_id === 'ten_reuse')
  assert.ok(row, 'healthz 应列出该租户的运行时')
  assert.equal(row.turns_total, 2)
  assert.equal(row.turns_active, 0)
  assert.equal(health.runtime_created, 1, '同一租户只创建过一次运行时')
})

test('跨租户读取会话返回 404 而不是 403', async () => {
  const session = await newSession('ten_owner')
  const response = await fetch(`${base}/sessions/${session.id}?tenant_id=ten_intruder&user_id=usr_1`, {
    headers: auth,
  })
  assert.equal(response.status, 404)
  const body = await response.json()
  assert.equal(body.error.code, 'not_found')

  // 跨租户发回合同样 404，且不暴露会话是否存在
  const turn = await runTurn('ten_intruder', session.id, '越权尝试')
  assert.equal(turn.status, 404)
})

test('回收运行时只释放内存，会话文件与其历史仍在', async () => {
  const victim = await newSession('ten_evict_me')
  const first = await runTurn('ten_evict_me', victim.id, '回收前的这一轮')
  assert.equal(first.status, 200)

  const file = join(dataDir, 'runtime', 'ten_evict_me', 'usr_1', `${victim.id}.json`)
  const beforeEvict = JSON.parse(await readFile(file, 'utf8'))
  assert.equal(beforeEvict.messages.length, 2)

  // 上限为 2：再进来两个新租户，把最久未用的 ten_evict_me 挤掉
  await new Promise((resolve) => setTimeout(resolve, 10))
  await newSession('ten_filler_a')
  await new Promise((resolve) => setTimeout(resolve, 10))
  await newSession('ten_filler_b')

  const afterEvictFile = JSON.parse(await readFile(file, 'utf8'))
  assert.equal(afterEvictFile.messages.length, 2, '回收不得删除会话内容')
  assert.equal(afterEvictFile.turns, 1)

  const health = await (await fetch(`${base}/healthz`, { headers: auth })).json()
  assert.ok(health.runtime_evicted >= 1, '应发生过回收')
  assert.ok(health.runtimes <= 2, `常驻运行时不得超过上限，实际 ${health.runtimes}`)

  // 回收后再次使用：运行时被重建，历史从磁盘读回并继续累加
  const second = await runTurn('ten_evict_me', victim.id, '回收后的这一轮')
  assert.equal(second.status, 200, JSON.stringify(second.body))
  assert.equal(second.body.session.turns, 2, '重建后仍能读回既有历史')
  assert.equal(second.body.session.message_count, 4)
})
