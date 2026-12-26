import { expect, type Page } from '@playwright/test'

/**
 * e2e 的公共前置：一个租户 + 一个管理员，全部通过公开接口创建。
 *
 * 不写数据库、不读内部 token：用例只走界面能走的路，
 * 这样接口契约一变这里会一起红，而不是悄悄绕过。
 */

export const API = process.env.E2E_API_URL || 'http://127.0.0.1:8080'

export interface Account {
  email: string
  password: string
  token: string
}

async function call(path: string, init: RequestInit & { token?: string } = {}): Promise<any> {
  const { token, headers, ...rest } = init
  const res = await fetch(`${API}/api${path}`, {
    ...rest,
    headers: {
      'content-type': 'application/json',
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...(headers as Record<string, string>),
    },
  })
  const text = await res.text()
  let body: any = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    body = text
  }
  if (!res.ok) throw new Error(`${init.method || 'GET'} ${path} -> ${res.status} ${text.slice(0, 200)}`)
  return body
}

export const api = {
  get: (path: string, token?: string) => call(path, { token }),
  post: (path: string, body: unknown, token?: string) => call(path, { method: 'POST', body: JSON.stringify(body), token }),
}

/** 每次跑用一个全新租户：互不干扰，也不污染演示数据。 */
export async function provision(): Promise<Account> {
  const stamp = `${Date.now()}${Math.floor(Math.random() * 1000)}`
  const email = `e2e${stamp}@ruopu.test`
  const password = 'E2e-Passw0rd-2026'
  const body = await api.post('/auth/register', {
    email,
    password,
    display_name: 'e2e',
    tenant_name: `e2e 团队 ${stamp}`,
  })
  // 接口返回的是 access_token（OAuth 命名），不是 token
  return { email, password, token: body.access_token }
}

/**
 * 走真实登录表单，不做 localStorage 注入——登录路径本身就是被测对象。
 *
 * 路由是 hash 模式：地址栏形如 `/#/login`，所以断言落在 token 上而不是 URL 上，
 * 否则 `/login#/` 这种中间态会把「已登录」误判成「还在登录页」。
 */
export async function login(page: Page, account: Account): Promise<void> {
  await page.goto('/#/login')
  await page.getByLabel('邮箱').fill(account.email)
  await page.getByLabel('密码').fill(account.password)
  await page.getByRole('button', { name: /^登录/ }).click()
  await page.waitForFunction(() => Boolean(localStorage.getItem('ruopu.token')), null, { timeout: 15_000 })
  await expect(page.getByRole('heading', { name: /登录|开通/ })).toHaveCount(0)
}

/** 造一条已完成的任务，供列表与详情使用。 */
export async function seedTask(account: Account, text: string): Promise<string> {
  const session = await api.post('/chat/sessions', { title: text }, account.token)
  await api.post(`/chat/sessions/${session.id}/messages`, { content: text }, account.token)
  return session.id as string
}
