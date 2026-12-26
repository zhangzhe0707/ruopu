const TOKEN_KEY = 'ruopu.ops.token'

export class ApiError extends Error {
  status: number
  code: string

  constructor(message: string, status: number, code = 'error') {
    super(message)
    this.status = status
    this.code = code
  }
}

export function readToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

export function writeToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* 存储不可用时本次会话仍可用 */
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('content-type')) headers.set('content-type', 'application/json')
  const token = readToken()
  if (token) headers.set('authorization', `Bearer ${token}`)

  let response: Response
  try {
    response = await fetch(`/api${path}`, { ...init, headers })
  } catch (err) {
    throw new ApiError(`网络不可达：${(err as Error).message}`, 0, 'network_error')
  }

  const text = await response.text()
  let payload: unknown = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = text
    }
  }
  if (!response.ok) {
    const error = (payload as { error?: { message?: string; code?: string } } | null)?.error
    throw new ApiError(error?.message || `请求失败（${response.status}）`, response.status, error?.code || 'error')
  }
  return payload as T
}

export function apiError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (err.status === 401) return '登录已失效，请重新登录'
    if (err.status === 403) return err.message || '没有权限执行该操作'
    return err.message
  }
  return err instanceof Error ? err.message : fallback
}
