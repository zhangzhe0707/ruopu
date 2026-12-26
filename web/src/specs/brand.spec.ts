import { describe, expect, it } from 'vitest'
import { applyBrand, sanitizeBrand } from '@design/lib/brand'

describe('brand', () => {
  it('白名单内的键生成 CSS 覆盖，非法值被忽略', () => {
    const { css, unknown } = sanitizeBrand({
      accent: '#0f766e',
      accentHover: 'blue',
      productName: 'ACME',
    } as never)
    expect(css).toContain('--c-accent: #0f766e')
    expect(css).not.toContain('accentHover')
    expect(unknown).toContain('accentHover')
  })

  it('应用后写入 style 标签并更新标题', () => {
    document.title = 'x — y'
    const merged = applyBrand({ productName: 'ACME', tagline: '内部智能体' })
    const style = document.getElementById('ruopu-brand')
    expect(style?.textContent).toContain('--c-accent')
    expect(document.title).toBe('ACME — 内部智能体')
    expect(merged.productName).toBe('ACME')
  })
})
