/**
 * 把一次请求的异常翻译成四态需要的三个值。
 *
 * `isUnknownOutcome` 只在 `api/client.ts` 定义一次：超时或没有拿到任何 HTTP
 * 响应。构件（design/ui）不直接依赖 web 的 client，因此由页面用这个函数换算，
 * 保证「未知」判断全站只有一个来源。
 */
import { apiError, isUnknownOutcome } from '@/api/client'

export interface AsyncFlags {
  error: string
  unknown: boolean
}

export function flagsFrom(error: unknown, fallback = '请求失败'): AsyncFlags {
  if (!error) return { error: '', unknown: false }
  return { error: apiError(error, fallback), unknown: isUnknownOutcome(error) }
}
