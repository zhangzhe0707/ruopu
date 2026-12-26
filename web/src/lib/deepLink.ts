/**
 * 引用定位协议：把检索结果 / 引用条上的 `deep_link` 换算成文档详情里的块。
 *
 * 后端给的链接形如 `/knowledge/doc_xxx?chunk=chk_yyy&page=2&paragraph=5`，
 * 可能带 origin，也可能带前导 `/#`。解析只认这四个参数，其余忽略。
 *
 * 块的匹配顺序按契约：先比 `page`，再比 `paragraph`，都为空时按分块序号折算比例。
 * 找不到不报错——原文可能已被重新解析，退回顶部并给出说明即可。
 */

export interface DeepLinkQuery {
  documentId: string
  chunkId: string
  page: number | null
  paragraph: number | null
}

export interface LocatableBlock {
  ordinal: number
  page: number | null
  paragraph: number | null
}

export function parseDeepLink(link: string): DeepLinkQuery | null {
  if (!link) return null
  let url: URL
  try {
    url = new URL(link.replace(/^#/, ''), 'http://ruopu.local')
  } catch {
    return null
  }
  /**
   * 两种写法都要认：history 模式 `/knowledge/doc_1?...`，以及 hash 路由
   * `http://host/#/knowledge/doc_1?...`（后者 URL 解析后 pathname 是 `/`，
   * 真正路径在 hash 里）。统一收敛成一个相对 URL 再取参数。
   */
  const inner = (() => {
    const raw = url.hash ? url.hash.slice(1) : `${url.pathname}${url.search}`
    try {
      return new URL(raw, 'http://ruopu.local')
    } catch {
      return null
    }
  })()
  if (!inner) return null
  const matched = /\/knowledge\/([^/?#]+)/.exec(inner.pathname)
  if (!matched) return null
  const toNumber = (value: string | null) => {
    if (!value) return null
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  return {
    documentId: matched[1],
    chunkId: inner.searchParams.get('chunk') || '',
    page: toNumber(inner.searchParams.get('page')),
    paragraph: toNumber(inner.searchParams.get('paragraph')),
  }
}

/** 块的 DOM 锚点：用序号而不是数组下标，重排时不会错位。 */
export function blockAnchor(ordinal: number): string {
  return `block-${ordinal}`
}

export function matchBlock(
  blocks: LocatableBlock[],
  target: { page?: number | null; paragraph?: number | null; ordinal?: number | null },
): number | null {
  if (!blocks.length) return null
  if (target.page != null) {
    const exact = blocks.find((block) => block.page === target.page && block.paragraph === target.paragraph)
    if (exact) return exact.ordinal
    const samePage = blocks.find((block) => block.page === target.page)
    if (samePage) return samePage.ordinal
  }
  if (target.paragraph != null) {
    const sameParagraph = blocks.find((block) => block.paragraph === target.paragraph)
    if (sameParagraph) return sameParagraph.ordinal
  }
  if (target.ordinal != null) {
    const ratio = Math.min(Math.max(target.ordinal, 0), 1)
    const index = Math.min(blocks.length - 1, Math.floor(ratio * blocks.length))
    return blocks[index].ordinal
  }
  return null
}

/** 滚动到块并给它 2 秒高亮；元素不存在时安静返回 false。 */
export function scrollToBlock(ordinal: number, highlightMs = 2000): boolean {
  if (typeof document === 'undefined') return false
  const element = document.getElementById(blockAnchor(ordinal))
  if (!element) return false
  element.scrollIntoView({ block: 'center', behavior: 'smooth' })
  element.classList.add('is-target')
  window.setTimeout(() => element.classList.remove('is-target'), highlightMs)
  return true
}
