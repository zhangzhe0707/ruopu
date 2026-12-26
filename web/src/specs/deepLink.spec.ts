import { describe, expect, it } from 'vitest'
import { blockAnchor, matchBlock, parseDeepLink } from '@/lib/deepLink'

const blocks = [
  { ordinal: 0, page: 1, paragraph: 0 },
  { ordinal: 1, page: 1, paragraph: 1 },
  { ordinal: 2, page: 2, paragraph: 0 },
]

describe('deepLink', () => {
  it('解析文档 id、分块 id、页码与段落，忽略 origin 与前导 #', () => {
    const parsed = parseDeepLink('http://127.0.0.1:3000/#/knowledge/doc_abc?chunk=chk_1&page=2&paragraph=3')
    expect(parsed).toEqual({ documentId: 'doc_abc', chunkId: 'chk_1', page: 2, paragraph: 3 })
  })

  it('缺少文档路径或空串时返回 null', () => {
    expect(parseDeepLink('')).toBeNull()
    expect(parseDeepLink('/chat/chs_1?chunk=chk_1')).toBeNull()
  })

  it('先按页码+段落精确命中', () => {
    expect(matchBlock(blocks, { page: 1, paragraph: 1 })).toBe(1)
  })

  it('段落对不上时退到同页第一块，再退到段落匹配', () => {
    expect(matchBlock(blocks, { page: 2, paragraph: 9 })).toBe(2)
    expect(matchBlock(blocks, { paragraph: 1 })).toBe(1)
  })

  it('只有比例序号时按比例折算，空列表返回 null', () => {
    expect(matchBlock(blocks, { ordinal: 1 })).toBe(2)
    expect(matchBlock([], { page: 1 })).toBeNull()
  })

  it('锚点用序号，便于重排后仍稳定', () => {
    expect(blockAnchor(7)).toBe('block-7')
  })
})
