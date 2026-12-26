import { describe, expect, it } from 'vitest'
import { renderMarkdown } from './markdown'

describe('renderMarkdown', () => {
  it('渲染常见 Markdown 结构', () => {
    const html = renderMarkdown('## 标题\n\n- 一\n- 二\n\n**加粗** 与 `code`')
    expect(html).toContain('<h2')
    expect(html).toContain('<li>一</li>')
    expect(html).toContain('<strong>加粗</strong>')
    expect(html).toContain('<code>code</code>')
  })

  it('保留换行与表格', () => {
    const html = renderMarkdown('第一行\n第二行\n\n| 列 | 值 |\n| --- | --- |\n| a | 1 |')
    expect(html).toContain('<br>')
    expect(html).toContain('<table>')
    expect(html).toContain('<td>1</td>')
  })

  it('拦截 javascript: 链接，保留 http 链接', () => {
    const html = renderMarkdown('[坏](javascript:alert(1)) [好](https://example.com/doc)')
    expect(html).not.toContain('javascript:')
    expect(html).toContain('href="https://example.com/doc"')
    expect(html).toContain('rel="noopener noreferrer"')
  })

  it('图片降级为替代文字，原生 HTML 被转义', () => {
    const html = renderMarkdown('![截图](https://example.com/a.png)\n\n<script>alert(1)</script>')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<script')
    expect(html).toContain('截图')
  })
})
