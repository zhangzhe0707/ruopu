/**
 * 运营会话：单一响应式实例。运营端只有一块状态，没必要引入额外状态库。
 */

import { computed, ref } from 'vue'
import { ApiError, api, readToken, writeToken } from '@/api/client'

interface LoginUser {
  id: string
  email: string
  role: string
  display_name?: string
}

interface LoginTenant {
  id: string
  name: string
  slug: string
}

interface LoginResponse {
  access_token: string
  user: LoginUser
  tenant: LoginTenant
}

const token = ref(readToken())
const email = ref('')
const tenantSlug = ref('')
const authed = computed(() => Boolean(token.value))

async function login(mail: string, password: string): Promise<void> {
  const data = await api<LoginResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email: mail, password }),
  })
  if (data.user.role !== 'platform_operator') {
    throw new ApiError('该账号不是平台运营账号，无法进入运营台', 403, 'forbidden')
  }
  token.value = data.access_token
  writeToken(data.access_token)
  email.value = data.user.email
  tenantSlug.value = data.tenant.slug
}

function logout(): void {
  token.value = ''
  writeToken('')
  email.value = ''
  tenantSlug.value = ''
}

export function useOpsSession() {
  return { token, email, tenantSlug, authed, login, logout }
}
