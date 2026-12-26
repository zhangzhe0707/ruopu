import axios, { AxiosError } from 'axios'

export const TOKEN_KEY = 'ruopu.token'

export const client = axios.create({
  baseURL: '/api',
  timeout: 30000,
  headers: { 'content-type': 'application/json' },
})

client.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) {
    config.headers = config.headers ?? {}
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

client.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const status = error.response?.status
    if (status === 401) {
      const url = error.config?.url ?? ''
      if (!url.includes('/auth/login') && !url.includes('/auth/register')) {
        localStorage.removeItem(TOKEN_KEY)
      }
    }
    return Promise.reject(error)
  },
)

export interface ApiErrorBody {
  error?: { code?: string; message?: string }
  detail?: unknown
}

/** 把后端统一错误信封翻译成一句可直接显示的中文。 */
export function apiError(error: unknown, fallback = '请求失败'): string {
  if (axios.isAxiosError(error)) {
    const body = error.response?.data as ApiErrorBody | undefined
    const message = body?.error?.message
    if (message) return message
    if (typeof body?.detail === 'string') return body.detail
    if (error.response?.status === 401) return '登录状态已失效，请重新登录'
    // 超时/断网无法判断服务端是否已经受理，这里只描述事实，不劝用户重试：
    // 对会写数据的请求，直接重试可能造成重复执行。
    if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') return '请求超时，结果未知'
    if (!error.response) return '无法连接后端服务'
    return `${fallback}（HTTP ${error.response.status}）`
  }
  if (error instanceof Error && error.message) return error.message
  return fallback
}

/**
 * 提交结果是否「未知」：超时或没有拿到任何 HTTP 响应。
 *
 * 这类情况不能按失败处理——服务端可能已经受理并正在执行。调用方应改为轮询核对，
 * 且不提供重试按钮，否则会重复计费与重复执行。
 */
export function isUnknownOutcome(error: unknown): boolean {
  if (!axios.isAxiosError(error)) return false
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') return true
  return !error.response
}

/** 后端返回的错误码，用于区分 配额/冲突 等分支。 */
export function apiErrorCode(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const body = error.response?.data as ApiErrorBody | undefined
    return body?.error?.code ?? ''
  }
  return ''
}

/** 下载文本响应（CSV 导出等）。 */
export async function downloadText(url: string, filename: string): Promise<void> {
  const response = await client.get(url, { responseType: 'blob' })
  const blob = new Blob([response.data as BlobPart], { type: 'text/csv;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  link.click()
  URL.revokeObjectURL(link.href)
}
