import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { TOKEN_KEY, client } from '@/api/client'

export interface SessionUser {
  id: string
  email: string
  display_name?: string
  role: string
}

export interface SessionTenant {
  id: string
  name: string
  slug?: string
  sales_mode?: string
}

interface MeResponse {
  user?: SessionUser
  tenant?: SessionTenant
  // 后端 /auth/me 实际返回扁平字段
  user_id?: string
  email?: string
  display_name?: string
  role?: string
  tenant_id?: string
  tenant_name?: string
  tenant_slug?: string
  sales_mode?: string
  roles?: string[]
}

export const useSession = defineStore('session', () => {
  const token = ref(localStorage.getItem(TOKEN_KEY) || '')
  const user = ref<SessionUser | null>(null)
  const tenant = ref<SessionTenant | null>(null)
  const ready = ref(false)

  const authed = computed(() => Boolean(token.value))
  const isAdmin = computed(() => {
    const role = user.value?.role || ''
    return role === 'owner' || role === 'admin'
  })
  const displayName = computed(() => user.value?.display_name || user.value?.email || '未登录')

  function setToken(value: string) {
    token.value = value
    if (value) localStorage.setItem(TOKEN_KEY, value)
    else localStorage.removeItem(TOKEN_KEY)
  }

  async function restore(): Promise<boolean> {
    if (!token.value) {
      ready.value = true
      return false
    }
    try {
      const { data } = await client.get<MeResponse>('/auth/me')
      // 兼容两种形状：登录/注册返回嵌套，/auth/me 返回扁平。
      // 若只解析嵌套，刷新页面后 role 会丢，管理员会被误判为只读。
      user.value =
        data.user ??
        (data.user_id
          ? {
              id: data.user_id,
              email: data.email || '',
              display_name: data.display_name,
              role: data.role || 'member',
            }
          : null)
      tenant.value =
        data.tenant ??
        (data.tenant_id
          ? {
              id: data.tenant_id,
              name: data.tenant_name || '',
              slug: data.tenant_slug,
              sales_mode: data.sales_mode,
            }
          : null)
      ready.value = true
      return true
    } catch {
      setToken('')
      user.value = null
      tenant.value = null
      ready.value = true
      return false
    }
  }

  async function login(email: string, password: string) {
    const { data } = await client.post<{ access_token: string; user: SessionUser; tenant: SessionTenant }>(
      '/auth/login',
      { email, password },
    )
    setToken(data.access_token)
    user.value = data.user
    tenant.value = data.tenant
    return data
  }

  async function register(payload: {
    email: string
    password: string
    display_name: string
    tenant_name: string
  }) {
    const { data } = await client.post<{ access_token: string; user: SessionUser; tenant: SessionTenant }>(
      '/auth/register',
      payload,
    )
    setToken(data.access_token)
    user.value = data.user
    tenant.value = data.tenant
    return data
  }

  /**
   * 私有化部署的首次初始化：创建第一个 owner 与团队。
   *
   * 与 register 的差别只在入口与语义：register 是 SaaS 的自助开通（可反复发生），
   * bootstrap 只能在「系统内零用户」时成功一次，服务端会拒绝第二次。
   */
  async function bootstrap(payload: {
    email: string
    password: string
    display_name: string
    tenant_name: string
  }) {
    const { data } = await client.post<{ access_token: string; user: SessionUser; tenant: SessionTenant }>(
      '/auth/bootstrap',
      payload,
    )
    setToken(data.access_token)
    user.value = data.user
    tenant.value = data.tenant
    return data
  }

  function logout() {
    setToken('')
    user.value = null
    tenant.value = null
  }

  return { token, user, tenant, ready, authed, isAdmin, displayName, restore, login, register, bootstrap, logout }
})
