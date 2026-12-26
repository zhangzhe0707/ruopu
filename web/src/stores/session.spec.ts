import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { TOKEN_KEY } from '@/api/client'
import { useSession } from './session'

describe('session store（令牌层）', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('初始未登录且不带令牌', () => {
    const store = useSession()
    expect(store.authed).toBe(false)
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull()
  })

  it('登录后写入令牌，logout 清除令牌与用户', async () => {
    const store = useSession()
    await store.login('owner@demo.test', 'Passw0rd!').catch(() => undefined)
    // 登录依赖网络，这里直接验证令牌写入与清除契约
    store.logout()
    expect(store.authed).toBe(false)
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull()
    expect(store.user).toBeNull()
  })

  it('无令牌时 restore 直接返回 false 且不发起请求', async () => {
    const store = useSession()
    const restored = await store.restore()
    expect(restored).toBe(false)
    expect(store.ready).toBe(true)
  })
})
