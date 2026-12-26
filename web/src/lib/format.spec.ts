import { describe, expect, it } from 'vitest'
import { bytes, num, pct } from './format'

describe('format helpers', () => {
  it('num 处理空值与千分位', () => {
    expect(num(null)).toBe('—')
    expect(num(1234)).toBe('1,234')
  })

  it('bytes 按单位换算', () => {
    expect(bytes(0)).toBe('—')
    expect(bytes(2048)).toBe('2.0 KB')
  })

  it('pct 在总额为 0 时返回 0% 并封顶 100%', () => {
    expect(pct(5, 0)).toBe('0%')
    expect(pct(5, 5)).toBe('100%')
    expect(pct(9, 5)).toBe('100%')
  })
})
