/**
 * 会话存储后端验收：file / sqlite 双后端、租户与用户双重过滤、一次性迁移、运行时端到端。
 *
 * 运行：node --test test/session-store.test.mjs
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { createServer as createNetServer } from 'node:net'
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const runtimeRoot = join(here, '..')

const { createFileStore } = await import('../src/store/file-store.mjs')
const { createSqliteStore } = await import('../src/store/sqlite-store.mjs')
const { migrateFilesToSqlite } = await import('../src/store/migrate.mjs')

async function tempDir(prefix) {
  return mkdtemp(join(tmpdir(), prefix))
}

// ------------------------------------------------------------------ file 后端

test('file 后端：沿用既有三级目录布局，跨租户与跨用户都读不到', async () => {
  const root = await tempDir('ruopu-file-store-')
  const store = createFileStore({ root })
  try {
    const session = await store.createSession({ tenantId: 'ten_a', userId: 'usr_1', title: 'A 的会话' })
    assert.match(store.sessionPath('ten_a', 'usr_1', session.id), /ten_a/)
    assert.match(store.sessionPath('ten_a', 'usr_1', session.id), /usr_1/)

    // 磁盘上确实是 <root>/<tenant>/<user>/<session>.json
    const onDisk = JSON.parse(await readFile(store.sessionPath('ten_a', 'usr_1', session.id), 'utf8'))
    assert.equal(onDisk.id, session.id)
    assert.equal(onDisk.tenant_id, 'ten_a')

    assert.equal(await store.loadSession({ tenantId: 'ten_b', userId: 'usr_1', sessionId: session.id }), null)
    assert.equal(await store.loadSession({ tenantId: 'ten_a', userId: 'usr_2', sessionId: session.id }), null)
    assert.equal((await store.listSessions({ tenantId: 'ten_b', userId: 'usr_1' })).length, 0)
    assert.equal((await store.listSessions({ tenantId: 'ten_a', userId: 'usr_1' })).length, 1)
  } finally {
    await store.close()
    await rm(root, { recursive: true, force: true })
  }
})

// ------------------------------------------------------------------ sqlite 后端

test('sqlite 后端：读写往返、跨租户读不到、拒绝跨租户覆盖', async () => {
  const dir = await tempDir('ruopu-sqlite-store-')
  const dbPath = join(dir, 'runtime', 'sessions.db')
  const store = createSqliteStore({ dbPath })
  try {
    const session = await store.createSession({ tenantId: 'ten_a', userId: 'usr_1', title: 'A' })
    session.messages.push({ role: 'user', content: '你好', at: new Date().toISOString() })
    session.turns = 1
    session.updated_at = new Date().toISOString()
    await store.persist(session)

    const loaded = await store.loadSession({ tenantId: 'ten_a', userId: 'usr_1', sessionId: session.id })
    assert.ok(loaded)
    assert.equal(loaded.messages.length, 1)
    assert.equal(loaded.turns, 1)

    // 双重过滤：换租户或换用户都必须读不到
    assert.equal(await store.loadSession({ tenantId: 'ten_b', userId: 'usr_1', sessionId: session.id }), null)
    assert.equal(await store.loadSession({ tenantId: 'ten_a', userId: 'usr_2', sessionId: session.id }), null)
    assert.equal((await store.listSessions({ tenantId: 'ten_b', userId: 'usr_1' })).length, 0)

    // 同一个 session_id 用另一个租户写入必须被拒绝，且不能改坏原行
    await assert.rejects(
      () => store.persist({ ...session, tenant_id: 'ten_b' }),
      /拒绝覆盖/,
    )
    const intact = await store.loadSession({ tenantId: 'ten_a', userId: 'usr_1', sessionId: session.id })
    assert.equal(intact.tenant_id, 'ten_a')
    assert.equal(intact.messages.length, 1)
  } finally {
    await store.close()
    await rm(dir, { recursive: true, force: true })
  }
})

// ------------------------------------------------------------------ 迁移

test('迁移把既有文件会话导入 sqlite，跳过损坏文件，可重复执行', async () => {
  const dataDir = await tempDir('ruopu-migrate-')
  const fileStore = createFileStore({ root: join(dataDir, 'runtime') })
  try {
    const session = await fileStore.createSession({ tenantId: 'ten_legacy', userId: 'usr_9', title: '历史会话' })
    session.messages.push({ role: 'user', content: '旧消息', at: new Date().toISOString() })
    session.turns = 1
    session.updated_at = new Date().toISOString()
    await fileStore.persist(session)

    // 一个损坏文件：迁移应跳过而不是整批失败
    const userDir = join(dataDir, 'runtime', 'ten_legacy', 'usr_9')
    await writeFile(join(userDir, 'broken.json'), '{ not json', 'utf8')

    const dbPath = join(dataDir, 'runtime', 'sessions.db')
    const first = await migrateFilesToSqlite({ dataDir, dbPath })
    assert.equal(first.scanned, 2)
    assert.equal(first.imported, 1)
    assert.equal(first.skipped, 1)
    assert.equal(first.tenants, 1)

    const second = await migrateFilesToSqlite({ dataDir, dbPath })
    assert.equal(second.imported, 1, '重复执行仍然导入同一会话，不产生重复行')

    const store = createSqliteStore({ dbPath })
    try {
      const loaded = await store.loadSession({ tenantId: 'ten_legacy', userId: 'usr_9', sessionId: session.id })
      assert.ok(loaded, '迁移后应能从 sqlite 读回')
      assert.equal(loaded.messages.length, 1)
      assert.equal(loaded.turns, 1)
      assert.equal(await store.loadSession({ tenantId: 'ten_other', userId: 'usr_9', sessionId: session.id }), null)
      assert.equal((await store.listSessions({ tenantId: 'ten_legacy', userId: 'usr_9' })).length, 1)
    } finally {
      await store.close()
    }
  } finally {
    await fileStore.close()
    await rm(dataDir, { recursive: true, force: true })
  }
})

// ------------------------------------------------------------------ 契约

test('两个后端都不提供只按 session_id 读取的入口', async () => {
  const dir = await tempDir('ruopu-store-contract-')
  const stores = [
    createFileStore({ root: join(dir, 'file-runtime') }),
    createSqliteStore({ dbPath: join(dir, 'sqlite', 'sessions.db') }),
  ]
  try {
    for (const store of stores) {
      const session = await store.createSession({ tenantId: 'ten_a', userId: 'usr_1', title: 'x' })
      // 缺租户、缺用户都不得读到
      assert.equal(await store.loadSession({ sessionId: session.id }), null, `${store.kind}: 缺租户与用户不能读到`)
      assert.equal(await store.loadSession({ tenantId: 'ten_a', sessionId: session.id }), null, `${store.kind}: 缺用户不能读到`)
      // 传字符串（仅 id）也不得读到
      assert.equal(await store.loadSession(session.id), null, `${store.kind}: 只传 id 不能读到`)
    }
  } finally {
    for (const store of stores) await store.close()
    await rm(dir, { recursive: true, force: true })
  }
})

// ------------------------------------------------------------------ 运行时端到端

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
      { type: 'delta', content: '[sqlite] 回包' },
      { type: 'usage', prompt_tokens: 5, completion_tokens: 3 },
      { type: 'done', stub: false },
    ]) {
      res.write(`${JSON.stringify(event)}\n`)
    }
    res.end()
  })
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => resolve({ server, url: `http://127.0.0.1:${server.address().port}` }))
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

/**
 * 等子进程真正退出（最多 timeoutMs）。
 *
 * Windows 上 SIGKILL 只是投递信号，进程退出与文件句柄释放是异步的；不等就删目录
 * 会撞 EBUSY（SQLite 的 -wal 还开着）。这一步是必要的等待，不是保险性的 sleep。
 */
function waitExit(child, timeoutMs = 5000) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve()
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, timeoutMs)
    child.once('exit', () => {
      clearTimeout(timer)
      resolve()
    })
  })
}

test('SESSION_STORE=sqlite 下运行时端到端可用，且不再落租户 JSON 文件', async () => {
  const dataDir = await tempDir('ruopu-sqlite-runtime-')
  const token = 'sqlite-store-token'
  const gateway = await startNdjsonGateway()
  const port = await freePort()
  const base = `http://127.0.0.1:${port}`
  const child = spawn(process.execPath, [join(runtimeRoot, 'src', 'index.mjs')], {
    env: {
      ...process.env,
      RUNTIME_PORT: String(port),
      INTERNAL_SERVICE_TOKEN: token,
      MODEL_GATEWAY_URL: gateway.url,
      RUOPU_DATA_DIR: dataDir,
      SESSION_STORE: 'sqlite',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  child.stdout.on('data', () => {})
  child.stderr.on('data', () => {})
  const auth = { 'x-internal-token': token, 'content-type': 'application/json' }

  try {
    const deadline = Date.now() + 20000
    let ready = false
    while (Date.now() < deadline && !ready) {
      try {
        ready = (await fetch(`${base}/healthz`, { headers: auth })).ok
      } catch {
        /* 还没起来 */
      }
      if (!ready) await new Promise((resolve) => setTimeout(resolve, 150))
    }
    assert.ok(ready, '运行时未在 20 秒内启动')

    const created = await (
      await fetch(`${base}/sessions`, {
        method: 'POST',
        headers: auth,
        body: JSON.stringify({ tenant_id: 'ten_sql', user_id: 'usr_1', title: 'sqlite 会话' }),
      })
    ).json()

    const turn = await (
      await fetch(`${base}/sessions/${created.id}/turns`, {
        method: 'POST',
        headers: auth,
        body: JSON.stringify({ tenant_id: 'ten_sql', user_id: 'usr_1', content: '你好', stream: false }),
      })
    ).json()
    assert.match(turn.reply, /\[sqlite\]/)
    assert.equal(turn.session.turns, 1)

    const list = await (
      await fetch(`${base}/sessions?tenant_id=ten_sql&user_id=usr_1`, { headers: auth })
    ).json()
    assert.equal(list.length, 1)
    assert.equal(list[0].id, created.id)

    // 跨租户列表为空
    const other = await (
      await fetch(`${base}/sessions?tenant_id=ten_other&user_id=usr_1`, { headers: auth })
    ).json()
    assert.equal(other.length, 0)

    // 数据落在 sqlite，没有生成租户目录
    assert.ok(existsSync(join(dataDir, 'runtime', 'sessions.db')), '应生成 sessions.db')
    const tenantDirs = await readdir(join(dataDir, 'runtime'), { withFileTypes: true })
    assert.equal(
      tenantDirs.filter((entry) => entry.isDirectory()).length,
      0,
      'sqlite 后端不应再创建租户目录',
    )
  } finally {
    if (!child.killed) child.kill('SIGKILL')
    gateway.server.close()
    await waitExit(child)
    // maxRetries 只在 EBUSY/EPERM 等可重试错误上生效，正好覆盖句柄迟释放的情况
    await rm(dataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 })
  }
})
