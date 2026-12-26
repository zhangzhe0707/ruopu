/**
 * 单实例内的公平性工具：输出计量与超时判定。
 *
 * 放在单独文件里，是为了让 router 的回合分支只关心「什么时候该中止」，
 * 不把计数细节散在条件里。
 */

/** 累计输出字节数（按 UTF-8 计，中文按 3 字节）。 */
export function byteLength(text) {
  return Buffer.byteLength(String(text ?? ''), 'utf8')
}

/**
 * 回合守卫：同时管理「硬超时」与「输出上限」两种中止原因。
 *
 * 用法：
 *   const guard = createTurnGuard({ timeoutMs, maxOutputBytes, onAbort })
 *   guard.addOutput(text)   // 超限时触发 onAbort('output_limit')
 *   guard.stop()
 */
export function createTurnGuard({ timeoutMs, maxOutputBytes, onAbort }) {
  let outputBytes = 0
  let reason = ''
  let stopped = false

  const timer = setTimeout(() => {
    if (stopped) return
    reason = 'timeout'
    onAbort(reason)
  }, Math.max(1, Number(timeoutMs) || 1))

  return {
    addOutput(text) {
      if (stopped || reason) return
      outputBytes += byteLength(text)
      if (outputBytes > Math.max(1, Number(maxOutputBytes) || 1)) {
        reason = 'output_limit'
        onAbort(reason)
      }
    },
    get outputBytes() {
      return outputBytes
    },
    get reason() {
      return reason
    },
    stop() {
      stopped = true
      clearTimeout(timer)
    },
  }
}
