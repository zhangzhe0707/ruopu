#!/usr/bin/env node
/**
 * 界面质量静态审计（14 道关卡里的第 14 道）。
 *
 * 来源：Impeccable 的 62 条检测规则里，能**只看源码判定**的那一部分。
 * 它解决的是「审美评审只发生在某一次对话里」的问题——评审可以靠提示词，
 * 但规则必须落成脚本才守得住。这里只实现 4 条，宁可少而准：
 *
 *   1) 按下反馈：有 :hover 的构件必须也有 :active（焦点环由 base.css 全局提供，另查一次）
 *   2) 控件刻度：交互类选择器的高度必须走 --h-* 令牌，不写死像素
 *   3) 间距网格：padding / margin / gap 的字面量必须是 2 的倍数且不超过 56
 *   4) 列表四态：用 LTable 或列表渲染的页面必须有 LAsyncState（加载/空/错误/未知）
 *
 * 明确不管的（要靠人眼或浏览器）：
 *   - 对比度（audit-theme.mjs）、可访问名与表格语义（audit-a11y.mjs）；
 *   - 层级、留白节奏、文案语气这类只能评审的判断；
 *   - 动画时长与曲线（audit-motion.mjs）。
 *
 * 用法：node design/scripts/audit-quality.mjs [目录…]
 * 退出码 0 = 无违规。
 */

import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const ROOTS = process.argv.slice(2)
const TARGETS = (ROOTS.length ? ROOTS : ['design/ui', 'web/src/views']).map((p) => resolve(ROOT, p))

/** 交互类选择器：这些选择器一旦写死高度，就会出现「同类控件高低不一」。 */
const CONTROL_SELECTOR = /(btn|button|input|select|combobox|trigger|segmented|switch|checkbox|radio|tab|menu__item|tree)/i
/** 间距字面量的允许上限：超过 56 的间距几乎总是布局常量，应由布局类负责。 */
const SPACING_MAX = 56
/** 低于这个高度的「控件」其实是构件几何（开关轨道、标签芯片、徽标），不套控件刻度。 */
const CONTROL_MIN = 26

function walk(dir) {
  const out = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    const st = statSync(full)
    if (st.isDirectory()) out.push(...walk(full))
    else if (name.endsWith('.vue')) out.push(full)
  }
  return out
}

const violations = []
const report = (file, line, rule, detail) => violations.push({ file: relative(ROOT, file), line, rule, detail })

/** 取出 <style> 段落并保持行号：规则只作用于样式，不误伤脚本里的字符串。 */
function styleBlocks(text) {
  const blocks = []
  for (const m of text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)) {
    const startLine = text.slice(0, m.index).split('\n').length
    blocks.push({ body: m[1], startLine })
  }
  return blocks
}

for (const root of TARGETS) {
  for (const file of walk(root)) {
    const text = readFileSync(file, 'utf8')
    const blocks = styleBlocks(text)

    for (const block of blocks) {
      const lines = block.body.split('\n')

      // 1) 按下反馈：见过 :hover 之后必须再见到 :active
      const hasHover = /:hover/.test(block.body)
      const hasActive = /:active/.test(block.body)
      if (hasHover && !hasActive) {
        const at = lines.findIndex((l) => l.includes(':hover'))
        report(file, block.startLine + at, 'press-state', '有 :hover 但没有 :active，按下时没有反馈')
      }

      lines.forEach((line, i) => {
        const decl = line.trim()
        if (!decl || decl.startsWith('/*') || decl.startsWith('*')) return

        // 2) 控件高度：交互类选择器不许写死像素高度
        const heightMatch = decl.match(/^height:\s*([0-9.]+)px\s*;?$/)
        if (heightMatch) {
          const value = Number(heightMatch[1])
          const lineNo = block.startLine + i
          // 往回找最近的选择器开头，判断它是不是交互控件
          let selector = ''
          for (let k = i - 1; k >= 0; k--) {
            const prev = lines[k].trim()
            if (prev.endsWith('{')) {
              selector = prev
              break
            }
          }
          if (CONTROL_SELECTOR.test(selector) && value >= CONTROL_MIN) {
            report(file, lineNo, 'control-height', `控件高度写死 ${value}px（应使用 --h-ctl / --h-ctl-sm / --h-ctl-lg）`)
          }
        }

        // 3) 间距网格：padding / margin / gap 的字面量必须落在 2px 网格内
        const spacingMatch = decl.match(/^(padding|margin|gap|row-gap|column-gap)(-[a-z]+)?:\s*([^;]+);?$/)
        if (spacingMatch && !decl.includes('var(')) {
          const values = spacingMatch[3].match(/-?\d+(?:\.\d+)?px/g) || []
          for (const raw of values) {
            const value = Number(raw.replace('px', ''))
            // 1px 是发丝线：既用来画分隔，也用来做 -1px 的描边对齐，不是间距
            if (Math.abs(value) <= 1) continue
            if (value % 2 !== 0 || Math.abs(value) > SPACING_MAX) {
              const lineNo = block.startLine + i
              report(file, lineNo, 'spacing-grid', `间距 ${raw} 不在 2px 网格内或超过 ${SPACING_MAX}px`)
            }
          }
        }
      })
    }
  }
}

// 4) 列表四态：用 LTable 或 v-for 列表的页面必须有 LAsyncState
const viewsDir = resolve(ROOT, 'web/src/views')
for (const file of walk(viewsDir)) {
  const text = readFileSync(file, 'utf8')
  const hasList = /<LTable/.test(text) || /<tbody/.test(text)
  const hasState = /<LAsyncState/.test(text)
  if (hasList && !hasState) {
    report(file, 1, 'list-states', '有列表渲染但没接入 LAsyncState（缺加载/空/错误/未知四态）')
  }
}

// 全局焦点环：只在 base.css 里定义一次，缺了它所有构件都只剩浏览器默认
const base = readFileSync(resolve(ROOT, 'design/styles/base.css'), 'utf8')
if (!/:focus-visible/.test(base)) {
  report(resolve(ROOT, 'design/styles/base.css'), 1, 'focus-ring', 'base.css 缺少全局 :focus-visible 规则')
}

if (violations.length === 0) {
  console.log('界面质量静态审计通过：按下反馈 / 控件刻度 / 间距网格 / 列表四态（0 违规）')
  process.exit(0)
}

console.log(`界面质量静态审计：${violations.length} 处违规`)
for (const v of violations) {
  console.log(`   ${v.file}:${v.line}  [${v.rule}]  ${v.detail}`)
}
process.exit(1)
