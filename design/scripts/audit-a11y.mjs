#!/usr/bin/env node
/**
 * 无障碍静态审计（只做**静态可判定**的规则，不假装能验证运行时行为）。
 *
 * 为什么需要它：无障碍退化是「一点点发生」的——新加一个只有 ⋯ 的按钮、
 * 一张忘了写 scope 的表，都能过掉评审和构建。主题审计已经证明这类机器约束
 * 有效，这里把同一思路用到无障碍上。
 *
 * 明确不管的（要靠人工 / 读屏实测）：
 *   - 焦点顺序是否合理、焦点陷阱是否真的生效（reka-ui 提供，靠用例与实机验证）；
 *   - 对比度（由 audit-theme.mjs 负责）；
 *   - 读屏软件的朗读顺序与语气。
 *
 * 用法：node design/scripts/audit-a11y.mjs [目录…]
 * 退出码 0 = 无违规。
 */

import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// 目标默认相对**仓库根**解析：无论从根目录还是 web/ 下调用，结果一致。
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const ROOTS = process.argv.slice(2)
const TARGETS = (ROOTS.length ? ROOTS : ['web/src', 'ops-web/src', 'design/ui']).map((p) =>
  resolve(ROOT, p),
)

const SYMBOL_ONLY = /^[\s·⋯…✕×‹›▾▴⌄⌃▦＋+\-−—><✓✔⌁⇪]*$/u
const INTERACTIVE = ['<button', '<a ', '<LButton', '<RouterLink', '<DialogClose']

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

function report(file, line, rule, detail) {
  violations.push({ file, line, rule, detail })
}

for (const root of TARGETS) {
  for (const file of walk(root)) {
    const text = readFileSync(file, 'utf8')
    const lines = text.split('\n')

    // 1) 只有符号的可交互元素必须有可访问名
    lines.forEach((line, i) => {
      if (!INTERACTIVE.some((tag) => line.includes(tag))) return
      if (/aria-label|aria-labelledby|:aria-label/.test(line)) return
      const inner = line.replace(/<[^>]*>/g, '').trim()
      if (inner && SYMBOL_ONLY.test(inner)) {
        report(file, i + 1, 'accessible-name', `只有符号「${inner}」的可交互元素缺少 aria-label`)
      }
    })

    // 2) 表头必须有 scope（跨行匹配：属性可能换行写）
    for (const m of text.matchAll(/<th\b[^>]*>/g)) {
      if (!/scope=/.test(m[0])) {
        report(file, text.slice(0, m.index).split('\n').length, 'table-scope', '<th> 缺少 scope="col"/"row"')
      }
    }

    // 3) 禁止正数 tabindex（会打乱 Tab 顺序）
    for (const m of text.matchAll(/tabindex="(\d+)"/g)) {
      if (Number(m[1]) > 0) {
        report(file, 0, 'tabindex', `tabindex="${m[1]}" 大于 0，会插队到自然焦点顺序之前`)
      }
    }

    // 4) 图片必须有 alt（本项目当前没有 <img>，留着防止以后引入时漏掉）
    lines.forEach((line, i) => {
      if (/<img\b/.test(line) && !/\balt=/.test(line)) {
        report(file, i + 1, 'img-alt', '<img> 缺少 alt')
      }
    })

    // 5) 表格必须有可访问名（多张表并排时读屏软件只会说「表格」）
    for (const m of text.matchAll(/<LTable\b([^>]*)>/gs)) {
      if (!/label=/.test(m[1])) {
        const line = text.slice(0, m.index).split('\n').length
        report(file, line, 'table-label', '<LTable> 缺少 label')
      }
    }

    // 6) 分段控件要么自带 label，要么处在 LField 内（由字段标签命名）
    for (const m of text.matchAll(/<LSegmented\b([^>]*)>/gs)) {
      if (/label=/.test(m[1])) continue
      const before = text.slice(0, m.index)
      const open = (before.match(/<LField\b/g) || []).length
      const close = (before.match(/<\/LField>/g) || []).length
      if (open <= close) {
        const line = before.split('\n').length
        report(file, line, 'group-label', '<LSegmented> 既无 label 也不在 LField 内')
      }
    }

    // 7) tablist 必须有名字
    lines.forEach((line, i) => {
      if (/role="tablist"/.test(line) && !/aria-label|aria-labelledby/.test(line)) {
        report(file, i + 1, 'tablist-label', 'role="tablist" 缺少 aria-label')
      }
    })
  }
}

const byRule = new Map()
for (const v of violations) byRule.set(v.rule, (byRule.get(v.rule) ?? 0) + 1)

if (violations.length === 0) {
  console.log(`无障碍静态审计通过：${TARGETS.join(' ')}（0 违规）`)
  process.exit(0)
}

console.log(`无障碍静态审计失败：${violations.length} 处`)
for (const [rule, count] of [...byRule].sort((a, b) => b[1] - a[1])) {
  console.log(`  ${rule}  ${count}`)
}
console.log('')
for (const v of violations.slice(0, 40)) {
  console.log(`${relative(process.cwd(), v.file)}:${v.line}  [${v.rule}]  ${v.detail}`)
}
if (violations.length > 40) console.log(`… 其余 ${violations.length - 40} 处略`)
process.exit(1)
