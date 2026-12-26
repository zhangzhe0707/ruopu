/**
 * Markdown 渲染：给对话正文用。
 *
 * marked 14 不再负责转义原生 HTML，所以这里做一遍白名单清洗，而不是依赖某个选项：
 * - 只保留 Markdown 常见标签；其余元素（script/style/iframe/img/…) 一律降级成文字；
 * - 只保留 a 的 href（限 http/https/mailto）与 code 的 class，其余属性全部去掉；
 * - 在 <template> 里解析：模板内容不会执行脚本，比直接 DOMParser 更安全。
 *
 * 这样不需要额外引入 DOMPurify，也不会把 `javascript:`、`onerror` 带进页面。
 */
import { marked } from 'marked'

const SAFE_LINK = /^(https?:|mailto:)/i

const ALLOWED_TAGS = new Set([
  'A',
  'BLOCKQUOTE',
  'BR',
  'CODE',
  'DEL',
  'EM',
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'HR',
  'LI',
  'OL',
  'P',
  'PRE',
  'S',
  'SPAN',
  'STRONG',
  'TABLE',
  'TBODY',
  'TD',
  'TH',
  'THEAD',
  'TR',
  'UL',
])

marked.setOptions({ gfm: true, breaks: true })

/**
 * 渲染缓存：输入框每敲一个字都会触发整个对话组件重渲染，
 * 没有缓存时每条历史消息都会被重新解析一遍，长会话会明显卡顿。
 */
const cache = new Map<string, string>()
const CACHE_LIMIT = 200

export function renderMarkdown(source: string): string {
  if (!source) return ''
  const cached = cache.get(source)
  if (cached !== undefined) return cached
  if (typeof document === 'undefined') return escapeHtml(source)

  const html = marked.parse(source, { async: false, gfm: true, breaks: true }) as string
  // script/style 先整体去掉，避免任何环境在模板解析阶段执行它们
  const stripped = html.replace(/<(script|style)\b[\s\S]*?<\/\1>/gi, '')
  const template = document.createElement('template')
  template.innerHTML = stripped

  sanitize(template.content)
  const output = template.innerHTML
  cache.set(source, output)
  if (cache.size > CACHE_LIMIT) {
    const oldest = cache.keys().next().value
    if (oldest !== undefined) cache.delete(oldest)
  }
  return output
}

function sanitize(root: DocumentFragment) {
  // 图片没有可保留的语义，先替换成替代文字，避免远程追踪像素（IMG 不在白名单里，随后会再解包一次）
  root.querySelectorAll('img').forEach((image) => {
    image.replaceWith(document.createTextNode(image.getAttribute('alt') ?? ''))
  })

  const doomed: Element[] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT)
  let node = walker.nextNode()
  while (node) {
    const element = node as Element
    if (!ALLOWED_TAGS.has(element.tagName)) doomed.push(element)
    node = walker.nextNode()
  }
  // 从最外层开始解包：父节点先变成文字，子节点自然随之移除
  for (const element of doomed) {
    if (!element.isConnected && !root.contains(element)) continue
    element.replaceWith(document.createTextNode(element.textContent ?? ''))
  }

  root.querySelectorAll('*').forEach((element) => {
    const keepHref = element.tagName === 'A' ? element.getAttribute('href') ?? '' : ''
    const keepClass = element.tagName === 'CODE' ? element.getAttribute('class') ?? '' : ''
    const keepTitle = element.tagName === 'A' ? element.getAttribute('title') ?? '' : ''
    for (const attribute of [...element.attributes]) {
      element.removeAttribute(attribute.name)
    }
    if (keepClass) element.setAttribute('class', keepClass)
    if (keepTitle) element.setAttribute('title', keepTitle)
    if (!keepHref) return
    if (!SAFE_LINK.test(keepHref)) return
    element.setAttribute('href', keepHref)
    element.setAttribute('target', '_blank')
    element.setAttribute('rel', 'noopener noreferrer')
  })
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}
