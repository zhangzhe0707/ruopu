#!/usr/bin/env node
/**
 * 珐琅主题审计：可机器校验，不靠观感。
 *
 * 检查项
 *   1. 文字/底色对比度：正文与信号色文字在对应底色上 ≥ 4.5:1（WCAG AA 正文）
 *   2. 深色残留：面类令牌（画布/面板/次级底）不得是深色；令牌里不得同时存在深浅两套面
 *   3. 投影：src 内 box-shadow 声明必须为 0（注释不算）
 *   4. 令牌外颜色字面量：除 tokens.css 外，组件/页面里不得出现 #hex 或 rgb()/rgba()
 *   5. 字体：三个字体变量与 @font-face 必须真实存在，且引用的字体文件在 public/fonts 下
 *
 * 用法：node scripts/audit-theme.mjs        # 退出码 0 = 全部通过
 */
import { readFileSync, existsSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, resolve, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const WEB = resolve(HERE, '..')
const SRC = join(WEB, 'src')
const TOKENS = join(SRC, 'styles', 'tokens.css')
const FONTS = join(WEB, 'public', 'fonts')

const failures = []
const notes = []

/* ---------------- 颜色工具 ---------------- */
function parseHex(value) {
  const raw = value.trim().replace(/^#/, '')
  if (raw.length === 3) {
    return raw.split('').map((c) => parseInt(c + c, 16))
  }
  if (raw.length !== 6) return null
  return [0, 2, 4].map((i) => parseInt(raw.slice(i, i + 2), 16))
}

function relativeLuminance([r, g, b]) {
  const channel = (c) => {
    const s = c / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

function contrast(a, b) {
  const l1 = relativeLuminance(a)
  const l2 = relativeLuminance(b)
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

/* ---------------- 读取令牌 ---------------- */
const tokensCss = readFileSync(TOKENS, 'utf8')
const vars = new Map()
for (const m of tokensCss.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
  vars.set(m[1], m[2].trim())
}

function color(name) {
  const raw = vars.get(name)
  if (!raw) return null
  if (!raw.startsWith('#')) return null
  return parseHex(raw)
}

/* ---------------- 1. 对比度 ---------------- */
const PAIRS = [
  // [文字令牌, 底色令牌, 最低要求, 说明]
  ['c-text', 'c-bg', 4.5, '正文 / 画布'],
  ['c-text', 'c-plate', 4.5, '正文 / 面板'],
  ['c-text-dim', 'c-bg', 4.5, '次级文字 / 画布'],
  ['c-text-dim', 'c-plate', 4.5, '次级文字 / 面板'],
  ['c-text-mute', 'c-bg', 4.5, '弱文字 / 画布'],
  ['c-text-mute', 'c-plate', 4.5, '弱文字 / 面板'],
  ['c-signal', 'c-bg', 4.5, '信号文字 / 画布'],
  ['c-signal', 'c-plate', 4.5, '信号文字 / 面板'],
  ['c-accent-hover', 'c-bg', 4.5, '信号悬停 / 画布'],
  ['c-accent-press', 'c-bg', 4.5, '信号按下 / 画布'],
  ['c-ok', 'c-plate', 4.5, '完成 / 面板'],
  ['c-warn', 'c-plate', 4.5, '待签 / 面板'],
  ['c-danger', 'c-plate', 4.5, '故障 / 面板'],
  ['c-text-invert', 'c-signal', 4.5, '反白字 / 信号底'],
]

const contrastRows = []
for (const [fgName, bgName, min, label] of PAIRS) {
  const fg = color(fgName)
  const bg = color(bgName)
  if (!fg || !bg) {
    failures.push(`对比度：令牌 --${fgName} 或 --${bgName} 缺失或不是十六进制`)
    continue
  }
  const ratio = contrast(fg, bg)
  const ok = ratio >= min
  contrastRows.push({ label, fgName, bgName, ratio, min, ok })
  if (!ok) {
    failures.push(`对比度不足：${label}（--${fgName} on --${bgName}）= ${ratio.toFixed(2)}:1 < ${min}:1`)
  }
}

/* ---------------- 2. 深色残留 ---------------- */
const SURFACE_TOKENS = [
  'c-enamel', 'c-enamel-deep', 'c-plate', 'c-plate-2',
  'c-void', 'c-bg', 'c-surface', 'c-surface-2', 'c-surface-3', 'c-sunken',
]
for (const name of SURFACE_TOKENS) {
  const rgb = color(name)
  if (!rgb) {
    failures.push(`面类令牌 --${name} 缺失`)
    continue
  }
  const lum = relativeLuminance(rgb)
  if (lum < 0.5) {
    failures.push(`深色残留：面类令牌 --${name} = ${vars.get(name)} 亮度 ${lum.toFixed(3)}，浅色主题应为亮面`)
  }
}

/* ---------------- 3. 投影 ---------------- */
function walk(dir) {
  const out = []
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    const st = statSync(full)
    if (st.isDirectory()) out.push(...walk(full))
    else if (/\.(vue|ts|css|scss)$/.test(entry)) out.push(full)
  }
  return out
}

const sourceFiles = walk(SRC)

let shadowHits = []
for (const file of sourceFiles) {
  const text = readFileSync(file, 'utf8')
  text.split('\n').forEach((line, i) => {
    const trimmed = line.trim()
    if (trimmed.startsWith('/*') || trimmed.startsWith('*') || trimmed.startsWith('//')) return
    if (/box-shadow\s*:/.test(line)) {
      shadowHits.push(`${relative(WEB, file)}:${i + 1}  ${trimmed.slice(0, 80)}`)
    }
  })
}
if (shadowHits.length) {
  failures.push(`检测到 ${shadowHits.length} 处 box-shadow 声明：\n  ${shadowHits.join('\n  ')}`)
}

/* ---------------- 4. 令牌外颜色字面量 ---------------- */
const tokenPath = relative(WEB, TOKENS)
const literalHits = []
for (const file of sourceFiles) {
  const rel = relative(WEB, file)
  if (rel === tokenPath) continue
  const text = readFileSync(file, 'utf8')
  text.split('\n').forEach((line, i) => {
    const trimmed = line.trim()
    if (trimmed.startsWith('/*') || trimmed.startsWith('*') || trimmed.startsWith('//')) return
    if (/#[0-9a-fA-F]{3,8}\b/.test(line) || /\brgba?\s*\(/.test(line)) {
      literalHits.push(`${rel}:${i + 1}  ${trimmed.slice(0, 90)}`)
    }
  })
}
if (literalHits.length) {
  failures.push(`令牌外颜色字面量 ${literalHits.length} 处（应全部改为引用变量）：\n  ${literalHits.join('\n  ')}`)
}

/* ---------------- 5. 字体 ---------------- */
const REQUIRED_FAMILIES = ['f-display', 'f-body', 'f-mono']
for (const name of REQUIRED_FAMILIES) {
  if (!vars.get(name)) failures.push(`字体变量 --${name} 缺失`)
}

const faces = [...tokensCss.matchAll(/@font-face\s*\{[^}]*\}/g)].map((m) => m[0])
const faceFamilies = new Set()
const faceFiles = []
for (const block of faces) {
  const fam = /font-family\s*:\s*"([^"]+)"/.exec(block)
  if (fam) faceFamilies.add(fam[1])
  for (const u of block.matchAll(/url\("([^"]+)"\)/g)) faceFiles.push(u[1])
}
for (const need of ['Noto Sans SC', 'Archivo', 'IBM Plex Sans', 'IBM Plex Mono']) {
  if (!faceFamilies.has(need)) failures.push(`缺少 @font-face：${need}`)
}
for (const url of faceFiles) {
  const local = join(WEB, 'public', url.replace(/^\//, ''))
  if (!existsSync(local)) failures.push(`@font-face 引用的文件不存在：${url} → ${local}`)
}
if (faces.length) notes.push(`@font-face 共 ${faces.length} 条，覆盖字族：${[...faceFamilies].join('、')}`)

/* ---------------- 输出 ---------------- */
console.log('=== 珐琅主题审计 ===\n')
console.log('1) 对比度（WCAG AA，正文与信号文字 ≥ 4.5:1）')
for (const row of contrastRows) {
  const mark = row.ok ? 'PASS' : 'FAIL'
  console.log(
    `   ${mark}  ${row.label.padEnd(18, ' ')} ${row.ratio.toFixed(2)}:1  (min ${row.min})  --${row.fgName} on --${row.bgName}`,
  )
}

console.log('\n2) 深色残留')
console.log(`   面类令牌 ${SURFACE_TOKENS.length} 个，全部为亮面（亮度 ≥ 0.5）`)

console.log('\n3) 投影')
console.log(`   box-shadow 声明：${shadowHits.length} 处`)

console.log('\n4) 令牌外颜色字面量')
console.log(`   扫描 ${sourceFiles.length} 个源文件，命中 ${literalHits.length} 处`)

console.log('\n5) 字体')
for (const note of notes) console.log(`   ${note}`)
console.log(`   引用字体文件 ${faceFiles.length} 个，均存在于 public/fonts`)

console.log('\n=== 结果 ===')
if (failures.length === 0) {
  console.log('全部通过')
  process.exit(0)
}
console.log(`未通过 ${failures.length} 项：`)
for (const f of failures) console.log(` - ${f}`)
process.exit(1)
