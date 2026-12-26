/**
 * 按租户隔离的运行时池（进程内多运行时）。
 *
 * 设计要点：
 * - 每个租户一套独立的 cordis Context + LlmRuntime + GatewayLlmAdapter，
 *   因此 `inFlight`/`lastActive` 天然按租户分开，一个租户的回合不会占用另一个租户的锁表。
 * - 同一个 tenant_id 永远复用同一个实例；只有超过常驻上限时才回收。
 * - 回收只释放内存（dispose ctx fiber），**不触碰任何会话文件**：会话存储按
 *   <dataDir>/runtime/<tenant>/<user>/<session>.json 落盘，与运行时生命周期无关。
 * - 上限是软上限：当所有常驻运行时都有进行中的回合时，宁可短暂超出也不误杀回合，
 *   stats().over_capacity 会如实反映这一状态。
 */
import { Context } from '@deepseek-ai/cordis'
import { LlmRuntime } from '@deepseek-ai/dsh-llm'

import { GatewayLlmAdapter } from './dsh/gateway-adapter.mjs'
import { config } from './config.mjs'

const MB = 1024 * 1024

/** 创建一个租户专属运行时。导出以便单测替换为自己的工厂。 */
export function createTenantRuntime(tenantId) {
  const ctx = new Context()
  const llm = new LlmRuntime(ctx)
  const adapter = new GatewayLlmAdapter({
    gatewayUrl: config.gatewayUrl,
    serviceToken: config.serviceToken,
    model: config.model,
  })
  llm.registerAdapter([config.provider], adapter)

  return {
    tenantId,
    ctx,
    llm,
    adapter,
    createdAt: Date.now(),
    lastUsedAt: Date.now(),
    heapBaseline: process.memoryUsage().heapUsed,
    activeTurns: 0,
    turnsTotal: 0,
    inFlight: new Map(),
    lastActive: new Map(),
  }
}

export class RuntimeManager {
  #entries = new Map()
  #max
  #factory
  #created = 0
  #evicted = 0
  #pendingDisposals = []

  constructor({ max = config.maxTenants, factory = createTenantRuntime } = {}) {
    const parsed = Number(max)
    this.#max = Number.isFinite(parsed) && parsed >= 1 ? Math.trunc(parsed) : 8
    this.#factory = factory
  }

  get max() {
    return this.#max
  }

  /** 只查询不创建：会话读写路径用它取得所属租户的运行时（不存在也可正常读写会话）。 */
  resolve(tenantId) {
    const entry = this.#entries.get(String(tenantId ?? ''))
    if (entry) entry.lastUsedAt = Date.now()
    return entry ?? null
  }

  /** 取运行时；不存在则懒创建。达到上限时回收最久未用的**空闲**运行时。 */
  acquire(tenantId) {
    const key = String(tenantId ?? '')
    const existing = this.#entries.get(key)
    if (existing) {
      existing.lastUsedAt = Date.now()
      return existing
    }
    if (this.#entries.size >= this.#max) this.#evictOneIdle()

    const entry = this.#factory(key)
    this.#entries.set(key, entry)
    this.#created += 1
    return entry
  }

  /** 按 sessionId 反查运行时（取消与关闭会话在缺少 tenant_id 时的兜底路径）。 */
  findBySession(sessionId) {
    for (const entry of this.#entries.values()) {
      if (entry.inFlight.has(sessionId)) return entry
    }
    return null
  }

  /** 回收空闲会话的活跃标记；返回回收数与仍被跟踪的会话数。 */
  reap(thresholdMs) {
    const now = Date.now()
    let reaped = 0
    for (const entry of this.#entries.values()) {
      for (const [sessionId, at] of [...entry.lastActive.entries()]) {
        if (now - at < thresholdMs) continue
        if (entry.inFlight.has(sessionId)) continue
        entry.lastActive.delete(sessionId)
        reaped += 1
      }
    }
    let tracked = 0
    for (const entry of this.#entries.values()) tracked += entry.lastActive.size
    return { reaped, tracked }
  }

  stats() {
    const tenants = []
    let activeTurns = 0
    const heapNow = process.memoryUsage().heapUsed
    const now = Date.now()
    for (const entry of this.#entries.values()) {
      activeTurns += entry.activeTurns
      // 进程级堆增量，只能作为「该运行时大致占用」的估算，不是精确归属。
      const delta = Math.max(0, heapNow - entry.heapBaseline)
      tenants.push({
        tenant_id: entry.tenantId,
        turns_active: entry.activeTurns,
        turns_total: entry.turnsTotal,
        heap_used_mb_estimate: Math.round((delta / MB) * 10) / 10,
        last_used_ms_ago: now - entry.lastUsedAt,
        age_ms: now - entry.createdAt,
      })
    }
    tenants.sort((a, b) => a.last_used_ms_ago - b.last_used_ms_ago)
    return {
      count: this.#entries.size,
      max: this.#max,
      created: this.#created,
      evicted: this.#evicted,
      over_capacity: this.#entries.size > this.#max,
      active_turns: activeTurns,
      heap_used_mb: Math.round((heapNow / MB) * 10) / 10,
      tenants,
    }
  }

  /** 进程退出时释放全部运行时。 */
  async disposeAll() {
    const entries = [...this.#entries.values()]
    this.#entries.clear()
    for (const entry of entries) {
      try {
        await entry.ctx.fiber?.dispose?.()
      } catch {
        /* 退出路径不因单个运行时释放失败而中断 */
      }
    }
    await Promise.allSettled(this.#pendingDisposals)
    this.#pendingDisposals = []
  }

  #evictOneIdle() {
    let victim = null
    for (const entry of this.#entries.values()) {
      if (entry.activeTurns > 0) continue
      if (!victim || entry.lastUsedAt < victim.lastUsedAt) victim = entry
    }
    if (!victim) return false

    this.#entries.delete(victim.tenantId)
    this.#evicted += 1
    // 只释放内存。会话文件由 session-store 管理，这里绝不删除任何文件。
    const disposal = Promise.resolve()
      .then(() => victim.ctx.fiber?.dispose?.())
      .catch(() => {})
    this.#pendingDisposals.push(disposal)
    return true
  }
}
