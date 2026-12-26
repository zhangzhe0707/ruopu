/**
 * 内嵌 widget 的消息协议。
 *
 * 宿主页与 iframe 之间只认这几条消息，且双向都校验 `source`：
 * - widget → host：`ready`（挂载完成）、`auth_required`（无可用令牌）、
 *   `done`（一次回答结束）、`error`（可读原因）；
 * - host → widget：`token`（一次性注入访问令牌）、`question`（代用户提问）、
 *   `theme`（跟随宿主深浅色）。
 *
 * 不引入 iframe 通信库：协议只有六条消息，一个 `postMessage` 就够；
 * 引库反而让宿主页必须再装一个 runtime。
 */

export type WidgetOutbound =
  | { type: 'ready'; version: string }
  | { type: 'auth_required' }
  | { type: 'done'; sessionId: string; messageId: string }
  | { type: 'error'; message: string }

export type HostInbound =
  | { type: 'token'; token: string }
  | { type: 'question'; text: string }
  | { type: 'theme'; theme: 'light' | 'dark' }

const ORIGIN_KEY = 'ruopu.embed.origin'

/** 宿主 origin 由 URL 参数给出，缺省时只接受同源消息（最保守的默认值）。 */
export function allowedOrigin(fallback = ''): string {
  if (typeof window !== 'object') return fallback
  const param = new URLSearchParams(window.location.search).get('origin')
  if (param && /^https?:\/\/[^/]+$/.test(param)) {
    try {
      window.sessionStorage.setItem(ORIGIN_KEY, param)
    } catch {
      /* 隐私模式写不进去，本次会话仍可用参数值 */
    }
    return param
  }
  try {
    return window.sessionStorage.getItem(ORIGIN_KEY) || window.location.origin
  } catch {
    return window.location.origin
  }
}

export function postToHost(message: WidgetOutbound, origin: string): void {
  if (typeof window !== 'object' || window.parent === window) return
  window.parent.postMessage(message, origin || window.location.origin)
}

/**
 * 接收宿主消息。`origin` 不匹配、`source` 不是父窗口、`type` 未知一律丢弃：
 * 内嵌场景最常见的漏洞是把任意窗口发来的 token 当真。
 */
export function onHostMessage(
  handler: (message: HostInbound) => void,
  origin: string,
): () => void {
  if (typeof window !== 'object') return () => {}
  const listener = (event: MessageEvent) => {
    if (event.source !== window.parent) return
    if (origin && event.origin !== origin) return
    const data = event.data as HostInbound | undefined
    if (!data || typeof data !== 'object' || typeof data.type !== 'string') return
    if (!['token', 'question', 'theme'].includes(data.type)) return
    handler(data)
  }
  window.addEventListener('message', listener)
  return () => window.removeEventListener('message', listener)
}

/** 宿主侧调用：向 iframe 发送消息。放在同一文件里，双方协议只有一处定义。 */
export function postToWidget(target: Window, message: HostInbound, origin: string): void {
  target.postMessage(message, origin)
}
