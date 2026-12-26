/**
 * 回合心跳：告诉平台后端「这一轮还活着」。
 *
 * 语义边界：
 * - 心跳只影响「何时判定悬挂」的时机，不影响回合结果。丢了若干次心跳，最坏情况是
 *   对账把一轮正在进行的长回合误判为悬挂——所以阈值必须远大于心跳间隔。
 * - 失败一律静默：心跳打不通时，回合本身不该因此失败。
 * - 按时间节流，不是每个 delta 都发一次，避免高频 token 输出把后端打爆。
 */
export function createHeartbeat({ turnId, tenantId, baseUrl, serviceToken, intervalMs = 2000 }) {
  if (!turnId) {
    return { enabled: false, pulse() {}, stop() {} }
  }

  const endpoint = `${String(baseUrl || '').replace(/\/+$/, '')}/api/internal/runtime/turns/${encodeURIComponent(turnId)}/heartbeat`
  let lastSentAt = 0
  let inFlight = false
  let stopped = false

  async function send() {
    if (stopped || inFlight) return
    inFlight = true
    try {
      await fetch(endpoint, {
        method: 'POST',
        headers: {
          'x-internal-token': serviceToken,
          'x-tenant-id': String(tenantId || ''),
          'content-type': 'application/json',
        },
        body: '{}',
      })
    } catch {
      // 心跳失败不影响回合执行
    } finally {
      inFlight = false
    }
  }

  return {
    enabled: true,
    pulse() {
      const now = Date.now()
      if (now - lastSentAt < intervalMs) return
      lastSentAt = now
      void send()
    },
    stop() {
      stopped = true
    },
  }
}
