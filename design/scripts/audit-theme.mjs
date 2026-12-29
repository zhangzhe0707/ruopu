#!/usr/bin/env node
/**
 * 双主题审计：可机器校验，不靠观感。
 *
 * 主题口径：:root 是浅色（默认），[data-theme="dark"] 是深色覆盖。
 * 视觉依据：OpenDesign 参考 ibm（IBM Blue 60 #0F62FE / Gray 100 #161616 / Gray 10 #F4F4F4）。
 *
 * 检查项
 *   0. 默认主题与关键色：theme.ts 的 DEFAULT_THEME 必须是 light；:root 的关键色必须等于约定值
 *   1. 深色覆盖完整：浅色定义的面/文字/强调/状态/遮罩变量，深色必须逐个覆盖
 *   2. 对比度：两套主题下正文、次级文字、弱文字、强调色、状态色在画布与面板上都 ≥ 4.5:1
 *   3. 令牌外颜色字面量：给定源码目录里，除本令牌文件外不得出现 #hex 或 rgb()/rgba()
 *   4. 字体：@font-face 引用的文件必须存在
 *   5. 明度阶梯：面类变量不少于四档且取值互异、跨度足够
 *   6. 投影与发光：允许极轻纸面投影，不允许大面积发光
 *
 * 用法（在应用目录执行）：
 *   node ../design/scripts/audit-theme.mjs                 # 审计 design/ui 与 ../web/src
 *   node ../design/scripts/audit-theme.mjs src             # 指定额外源码目录
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const DESIGN = resolve(HERE, '..')
const TOKENS = join(DESIGN, 'styles', 'tokens.css')
const FONTS_CSS = join(DESIGN, 'styles', 'fonts.css')
const THEME_TS = join(DESIGN, 'lib', 'theme.ts')

const warnings = []
const failures = []
const lines = []

/** 按选择器取声明块：要求选择器出现在行首，避免命中注释里的同名字样。 */
function readBlock(css, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const re = new RegExp(`^${escaped}\\s*\\{`, 'm')
  const match = re.exec(css)
  if (!match) return ''
  const open = css.indexOf('{', match.index)
  let depth = 0
  for (let i = open; i < css.length; i += 1) {
    if (css[i] === '{') depth += 1
    else if (css[i] === '}') {
      depth -= 1
      if (depth === 0) return css.slice(open + 1, i)
    }
  }
  return ''
}

function declarations(block) {
  const map = new Map()
  for (const raw of block.split(';')) {
    const line = raw.replace(/\/\*[\s\S]*?\*\//g, '').trim()
    if (!line || !line.startsWith('--')) continue
    const at = line.indexOf(':')
    if (at < 0) continue
    map.set(line.slice(0, at).trim(), line.slice(at + 1).trim())
  }
  return map
}

function resolveVar(name, map, seen = new Set()) {
  if (seen.has(name)) return ''
  seen.add(name)
  const value = map.get(name)
  if (!value) return ''
  const ref = value.match(/^var\((--[a-z0-9-]+)\)$/i)
  if (ref) return resolveVar(ref[1], map, seen)
  return value
}

function parseColor(raw) {
  const value = String(raw || '').trim()
  const hex = value.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i)
  if (hex) {
    const h = hex[1].length === 3 ? hex[1].split('').map((c) => c + c).join('') : hex[1]
    return [0, 2, 4].map((i) => Number.parseInt(h.slice(i, i + 2), 16) / 255)
  }
  const rgb = value.match(/^rgba?\(([^)]+)\)$/i)
  if (rgb) {
    const parts = rgb[1].split(',').map((p) => Number.parseFloat(p))
    if (parts.length >= 3) return parts.slice(0, 3).map((v) => v / 255)
  }
  return null
}

function luminance(rgb) {
  const [r, g, b] = rgb.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(a, b) {
  const [l1, l2] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (l1 + 0.05) / (l2 + 0.05)
}

const css = readFileSync(TOKENS, 'utf8')
const base = declarations(readBlock(css, ':root'))
const darkOverride = declarations(readBlock(css, '[data-theme="dark"]'))

const themes = [
  { name: '浅色（默认）', map: base, overrides: base },
  { name: '深色（可选）', map: new Map([...base, ...darkOverride]), overrides: darkOverride },
]

/* ---- 0. 默认主题与关键色 ---- */
lines.push('0) 默认主题与关键色')
const themeSrc = readFileSync(THEME_TS, 'utf8')
const defaultMatch = themeSrc.match(/DEFAULT_THEME[^=]*=\s*'(dark|light)'/)
if (!defaultMatch || defaultMatch[1] !== 'light') {
  failures.push(`DEFAULT_THEME 应为 'light'，实际：${defaultMatch ? defaultMatch[1] : '未找到'}`)
  lines.push(`   FAIL  DEFAULT_THEME=${defaultMatch ? defaultMatch[1] : 'missing'}`)
} else {
  lines.push("   PASS  DEFAULT_THEME='light'")
}

const expectedLight = {
  '--c-bg': '#f4f4f4',
  '--c-surface': '#ffffff',
  '--c-surface-2': '#f8f8f8',
  '--c-text': '#161616',
  '--c-text-dim': '#525252',
  '--c-line': '#e0e0e0',
  '--c-accent': '#0f62fe',
  '--c-attention': '#8d6708',
}
for (const [key, want] of Object.entries(expectedLight)) {
  const got = String(resolveVar(key, base)).trim().toLowerCase()
  const ok = got === want
  if (!ok) failures.push(`关键色 ${key} 应为 ${want}，实际 ${got || '缺失'}`)
  lines.push(`   ${ok ? 'PASS' : 'FAIL'}  ${key} ${got || '(missing)'}`)
}

/* ---- 1. 深色覆盖完整性 ---- */
const critical = [
  '--c-void', '--c-bg', '--c-surface', '--c-surface-2', '--c-surface-3', '--c-sunken',
  '--c-line', '--c-line-strong',
  '--c-text', '--c-text-dim', '--c-text-mute', '--c-text-invert',
  '--c-accent', '--c-accent-hover', '--c-accent-press',
  '--c-attention', '--c-ok', '--c-warn', '--c-fault',
  '--c-scrim', '--glass-bg', '--glass-border',
]
const missing = critical.filter((key) => !darkOverride.has(key))
lines.push('1) 深色主题覆盖')
if (missing.length) {
  failures.push(`深色主题缺少 ${missing.length} 个关键变量：${missing.join(', ')}`)
  lines.push(`   FAIL  缺少：${missing.join(', ')}`)
} else {
  lines.push(`   PASS  ${critical.length} 个关键变量全部覆盖（面/线/文字/强调/状态/遮罩/玻璃）`)
}

/* ---- 2. 对比度 ---- */
const surfaces = ['--c-bg', '--c-surface', '--c-surface-2']
const foregrounds = [
  ['--c-text', '正文', 4.5],
  ['--c-text-dim', '次级文字', 4.5],
  ['--c-text-mute', '弱文字', 4.5],
  ['--c-accent', '强调色', 4.5],
  ['--c-attention', '待处理', 4.5],
  ['--c-ok', '完成', 4.5],
  ['--c-warn', '待定', 4.5],
  ['--c-fault', '故障', 4.5],
]
lines.push('2) 对比度（WCAG AA，正文与状态文字 ≥ 4.5:1）')
for (const theme of themes) {
  const rows = []
  for (const surface of surfaces) {
    const bg = parseColor(resolveVar(surface, theme.map))
    if (!bg) {
      failures.push(`${theme.name} ${surface} 无法解析为颜色`)
      continue
    }
    for (const [fgKey, label, min] of foregrounds) {
      const fg = parseColor(resolveVar(fgKey, theme.map))
      if (!fg) {
        failures.push(`${theme.name} ${fgKey} 无法解析为颜色`)
        continue
      }
      const ratio = contrast(fg, bg)
      const ok = ratio >= min
      if (!ok) failures.push(`${theme.name} ${label}/${surface} 仅 ${ratio.toFixed(2)}:1`)
      rows.push(`   ${ok ? 'PASS' : 'FAIL'}  ${theme.name.padEnd(8)} ${label}/${surface.replace('--c-', '')} ${ratio.toFixed(2)}:1`)
    }
  }
  const invertFg = parseColor(resolveVar('--c-text-invert', theme.map))
  const accent = parseColor(resolveVar('--c-accent', theme.map))
  if (invertFg && accent) {
    const ratio = contrast(invertFg, accent)
    const ok = ratio >= 4.5
    if (!ok) failures.push(`${theme.name} 反白字/强调底 仅 ${ratio.toFixed(2)}:1`)
    rows.push(`   ${ok ? 'PASS' : 'FAIL'}  ${theme.name.padEnd(8)} 反白字/accent ${ratio.toFixed(2)}:1`)
  }
  lines.push(...rows)
}

/* ---- 3. 令牌外颜色字面量 ---- */
const SKIP_DIRS = new Set(['node_modules', 'dist', '__pycache__', '.venv', 'tmp'])
function walk(dir, out = []) {
  if (!existsSync(dir)) return out
  for (const name of readdirSync(dir)) {
    if (SKIP_DIRS.has(name)) continue
    const full = join(dir, name)
    const stat = statSync(full)
    if (stat.isDirectory()) walk(full, out)
    else if (/\.(vue|ts|css|scss)$/.test(name) && !name.endsWith('.spec.ts') && !full.endsWith(TOKENS)) out.push(full)
  }
  return out
}

const extra = process.argv.slice(2)
const targets = [join(DESIGN, 'ui'), ...extra.map((p) => resolve(process.cwd(), p))]
const colorLiteral = /#[0-9a-fA-F]{3,8}\b|\brgba?\(/g
let literalHits = 0
let scanned = 0
for (const file of targets.flatMap((dir) => walk(dir))) {
  scanned += 1
  const text = readFileSync(file, 'utf8')
  for (const match of text.matchAll(colorLiteral)) {
    literalHits += 1
    failures.push(`颜色字面量 ${match[0]} 出现在 ${file}`)
  }
}
lines.push('3) 令牌外颜色字面量')
lines.push(`   ${literalHits === 0 ? 'PASS' : 'FAIL'}  扫描 ${scanned} 个源文件，命中 ${literalHits} 处`)

/* ---- 4. 字体 ---- */
const fontsCss = readFileSync(FONTS_CSS, 'utf8')
const urls = [...fontsCss.matchAll(/url\("([^"]+)"\)/g)].map((m) => m[1])
const fontMissing = urls.filter((u) => !existsSync(resolve(dirname(FONTS_CSS), u)))
const faces = (fontsCss.match(/@font-face/g) || []).length
lines.push('4) 字体')
if (fontMissing.length) {
  failures.push(`字体文件缺失：${fontMissing.join(', ')}`)
  lines.push(`   FAIL  ${fontMissing.length} 个字体文件不存在`)
} else {
  lines.push(`   PASS  ${faces} 条 @font-face，${urls.length} 个字体文件均存在`)
}

/* ---- 5. 明度阶梯 ---- */
const ladder = ['--c-bg', '--c-surface', '--c-surface-2', '--c-surface-3']
lines.push('5) 明度阶梯')
for (const theme of themes) {
  const values = ladder.map((key) => parseColor(resolveVar(key, theme.map)))
  if (values.some((v) => !v)) {
    failures.push(`${theme.name} 明度阶梯存在无法解析的变量`)
    continue
  }
  const lums = values.map(luminance)
  const distinct = new Set(lums.map((v) => v.toFixed(3))).size === lums.length
  const span = Math.max(...lums) - Math.min(...lums)
  const ok = distinct && span >= 0.015
  if (!ok) {
    failures.push(`${theme.name} 明度阶梯不足四档或跨度过小（distinct=${distinct}, span=${span.toFixed(3)}）`)
  }
  lines.push(
    `   ${ok ? 'PASS' : 'FAIL'}  ${theme.name} ${ladder.length} 档（互异=${distinct}，跨度=${span.toFixed(3)}）：${lums.map((v) => v.toFixed(3)).join(' / ')}`,
  )
}

/* ---- 6. 投影：允许极轻纸面投影，不允许大面积发光 ---- */
lines.push('6) 投影与发光')
const glow = [...readFileSync(TOKENS, 'utf8').matchAll(/(text-shadow|box-shadow)\s*:\s*([^;]+);/g)]
  .filter((m) => /(\d{3,}px)/.test(m[2]) || /rgba?\([^)]*,\s*0?\.[5-9]/.test(m[2]))
lines.push(`   ${glow.length === 0 ? 'PASS' : 'WARN'}  投影 ${(readFileSync(TOKENS, 'utf8').match(/--shadow-[123]:/g) || []).length} 档，疑似大面积发光 ${glow.length} 处`)
if (glow.length) warnings.push('检测到疑似大面积发光阴影，请人工确认')

/* ---- 输出 ---- */
console.log(lines.join('\n'))
console.log('\n=== 结果 ===')
if (failures.length) {
  console.log(`FAIL（${failures.length} 项）`)
  for (const item of failures.slice(0, 40)) console.log(` - ${item}`)
  process.exit(1)
}
if (warnings.length) {
  for (const item of warnings) console.log(`WARN ${item}`)
}
console.log('全部通过')
