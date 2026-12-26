import { describe, expect, it } from 'vitest'
import { onHostMessage, postToHost } from '@/embed/bridge'

describe('embed bridge', () => {
  it('只接受父窗口且 origin 匹配的消息', async () => {
    const received: string[] = []
    const off = onHostMessage((message) => received.push(message.type), 'https://host.test')

    // 伪造来源：origin 不匹配
    window.dispatchEvent(
      new MessageEvent('message', { data: { type: 'token', token: 'x' }, origin: 'https://evil.test' }),
    )
    // 未知类型
    window.dispatchEvent(
      new MessageEvent('message', { data: { type: 'unknown' }, origin: 'https://host.test' }),
    )
    expect(received).toHaveLength(0)
    off()
  })

  it('非内嵌场景下 postToHost 不抛错', () => {
    expect(() => postToHost({ type: 'auth_required' }, '')).not.toThrow()
  })
})
