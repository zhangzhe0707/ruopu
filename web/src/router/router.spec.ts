import { beforeEach, describe, expect, it } from 'vitest'
import router from '@/router'

const BUSINESS_NAMES = [
  'admin',
  'admin-identity',
  'agents',
  'api-keys',
  'approvals',
  'audit',
  'chat',
  'cost',
  'data-sources',
  'developers',
  'diagnostics',
  'document',
  'knowledge',
  'knowledge-eval',
  'login',
  'models',
  'observability',
  'observability-traces',
  'schedules',
  'skills',
  'tasks',
  'usage',
  'workflow-design',
  'workflow-tasks',
  'workflows',
  'workspace',
]

describe('router', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('注册了 26 条业务路由', () => {
    // 别名（/workspace）会额外产生一条同名记录，这里按名称去重
    const names = new Set(
      router
        .getRoutes()
        .map((record) => record.name)
        .filter((name): name is string => typeof name === 'string' && name.length > 0),
    )
    expect([...names].sort()).toEqual(BUSINESS_NAMES)
  })

  // 这条要逐个动态 import 26 个视图，冷启动在繁忙机器上会超过默认 5 秒
  // （实测 4999–5007ms 反复卡在边缘），因此显式放宽超时，避免把机器忙当成路由坏了。
  it('每条路由都能解析到视图，且视图模块可真实加载', async () => {
    const paths = [
      '/login',
      '/',
      '/chat',
      '/chat/ses_demo',
      '/tasks',
      '/knowledge',
      '/knowledge/eval',
      '/knowledge/doc_demo',
      '/skills',
      '/approvals',
      '/workflows',
      '/workflows/design',
      '/workflows/tasks',
      '/schedules',
      '/usage',
      '/usage/cost',
      '/observability',
      '/observability/traces',
      '/audit',
      '/admin',
      '/admin/identity',
      '/developers',
      '/data-sources',
      '/agents',
      '/models',
      '/api-keys',
      '/diagnostics',
    ]

    for (const path of paths) {
      const resolved = router.resolve(path)
      expect(resolved.matched.length, `${path} 未匹配到路由`).toBeGreaterThan(0)
      const record = resolved.matched[0]
      const component = record.components?.default as unknown
      expect(component, `${path} 缺少视图组件`).toBeTruthy()

      if (typeof component === 'function') {
        const loaded = await (component as () => Promise<{ default?: unknown }>)()
        expect(loaded.default, `${path} 视图模块无默认导出`).toBeTruthy()
      }
    }
  }, 30_000)

  it('未登录访问受限页会跳转登录页', async () => {
    await router.push('/knowledge')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('login')
  })
})
