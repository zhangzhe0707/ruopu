#!/usr/bin/env node
/**
 * 动效静态审计（15 道关卡里的第 15 道）。
 *
 * 解决的问题：动效最容易退化的地方不是「没有动画」，而是**又冒出写死的时长与曲线**。
 * 一个人加 250ms、另一个人加 210ms，第三个用 ease-in-out，三个月后就没法统一调手感。
 * 这条关卡把「时长与曲线只能来自令牌」变成机器约束。
 *
 * 四条规则：
 *   1) 令牌齐全：--ease-out / --ease-in / --ease-standard 与 --dur-1..4、--dur-exit 都存在
 *   2) 不写死时长：transition / animation 里的时间值必须是 var(--dur-*)
 *   3) 不私自造曲线：曲线必须是 var(--ease-*)，只有无限循环的旋转允许 linear
 *   4) 有减速兜底：base.css 必须提供全局 prefers-reduced-motion 分支
 *
 * 用法：node design/scripts/audit-motion.mjs [目录…]
 * 退出码 0 = 无违规。
 */

import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const TOKENS = resolve(ROOT, 'design/styles/tokens.css')
const BASE = resolve(ROOT, 'design/styles/base.css')
const ROOTS = process.argv.slice(2)
const TARGETS = (ROOTS.length ? ROOTS : ['design/ui', 'web/src']).map((p) => resolve(ROOT, p))

const REQUIRED_TOKENS = [
  '--ease-out',
  '--ease-in',
  '--ease-standard',
  '--dur-1',
  '--dur-2',
  '--dur-3',
  '--dur-4',
  '--dur-exit',
]

/** 文本类文件；顺带扫 .css，因为设计层样式会在那里长出来。 */
const EXTENSIONS = ['.vue', '.css']

function walk(dir) {
  const out = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    const st = statSync(full)
    if (st.isDirectory()) out.push(...walk(full))
    else if (EXTENSIONS.some((ext) => name.endsWith(ext))) out.push(full)
  }
  return out
}

const violations = []
const report = (file, line, rule, detail) => violations.push({ file: relative(ROOT, file), line, rule, detail })

// 1) 令牌齐全
const tokensText = readFileSync(TOKENS, 'utf8')
for (const token of REQUIRED_TOKENS) {
  if (!new RegExp(`${token}\\s*:`).test(tokensText)) {
    report(TOKENS, 1, 'tokens', `缺少动效令牌 ${token}（时长与曲线必须是可统一调整的变量）`)
  }
}

// 4) 减速兜底
if (!/prefers-reduced-motion/.test(readFileSync(BASE, 'utf8'))) {
  report(BASE, 1, 'reduced-motion', 'base.css 缺少全局 prefers-reduced-motion 分支')
}

// 2)3) 时长与曲线必须走令牌
for (const root of TARGETS) {
  for (const file of walk(root)) {
    const text = readFileSync(file, 'utf8')
    text.split('\n').forEach((line, i) => {
      const decl = line.trim()
      const isMotion = /^(transition|animation)(-[a-z]+)?\s*:/.test(decl)
      if (!isMotion) return
      if (/^animation\s*:\s*none/.test(decl)) return

      // 裸时间值：120ms / .2s
      const bareTime = decl.match(/(?:^|[\s,])(\d+(?:\.\d+)?)(m?s)(?=[\s,;]|$)/)
      if (bareTime && !decl.includes('var(--dur')) {
        report(file, i + 1, 'duration-token', `时长写死 ${bareTime[1]}${bareTime[2]}，应使用 var(--dur-1..4)`)
      } else if (bareTime && decl.includes('var(--dur')) {
        report(file, i + 1, 'duration-token', `时长 ${bareTime[1]}${bareTime[2]} 与令牌混用，统一走 var(--dur-*)`)
      }

      // 裸曲线：cubic-bezier(...) / ease-in-out 之类
      const bareCurve = decl.match(/(cubic-bezier\([^)]*\)|ease-in-out|ease-out|ease-in|ease)(?=[\s,;]|$)/)
      if (bareCurve && !decl.includes('var(--ease')) {
        report(file, i + 1, 'easing-token', `曲线写死「${bareCurve[1]}」，应使用 var(--ease-out/in/standard)`)
      }

      // 无限循环的旋转允许 linear（它本来就没有加速度可言）
      if (/\blinear\b/.test(decl) && !/infinite/.test(decl)) {
        report(file, i + 1, 'easing-linear', 'linear 只允许用在无限循环的旋转上')
      }
    })
  }
}

if (violations.length === 0) {
  console.log('动效静态审计通过：令牌齐全 / 时长与曲线走令牌 / 减速兜底（0 违规）')
  process.exit(0)
}

console.log(`动效静态审计：${violations.length} 处违规`)
for (const v of violations.slice(0, 60)) {
  console.log(`   ${v.file}:${v.line}  [${v.rule}]  ${v.detail}`)
}
if (violations.length > 60) console.log(`   …… 其余 ${violations.length - 60} 处省略`)
process.exit(1)
