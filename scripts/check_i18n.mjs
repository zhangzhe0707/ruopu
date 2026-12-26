#!/usr/bin/env node
/**
 * 国际化进度棘轮：统计模板与脚本里「非注释中文」，只允许下降。
 *
 * 为什么是棘轮而不是「必须为 0」：把 1.2 万字中文一次性抽成词条，等于把
 * 全部页面重写一遍，风险远大于收益（本项目当前没有非中文客户）。这条门禁
 * 保证的是一件更重要的事——数字不会悄悄变多：新写的页面必须走 `t()`。
 *
 * 用法：
 *   node scripts/check_i18n.mjs            # 校验
 *   node scripts/check_i18n.mjs --write    # 把当前值写成基线（只允许在确实下降时用）
 */
import { readFileSync, readdirSync, statSync, writeFileSync, existsSync } from 'node:fs'
import { join, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const BASELINE = join(ROOT, 'scripts/i18n-baseline.json')
const HAN = /[\u4e00-\u9fff]/g

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    const info = statSync(full)
    if (info.isDirectory()) walk(full, out)
    else if (/\.(vue|ts)$/.test(name)) out.push(full)
  }
  return out
}

/** 去掉注释后再数：注释里的中文不算「待翻译」。 */
function countHan(text) {
  const stripped = text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:])\/\/[^\n]*/g, '$1')
    .replace(/<!--[\s\S]*?-->/g, '')
  return (stripped.match(HAN) || []).length
}

const files = [
  ...walk(join(ROOT, 'web/src')),
  ...walk(join(ROOT, 'design/ui')),
  // 单测文件不进统计：用例名是给开发者看的，不随产品语言切换，
  // 也不是「待翻译的界面文案」。把它们算进来会让「多写一个测试」
  // 变成棘轮失败，逼着人为了过门禁去改测试描述。
].filter((file) => {
  // Windows 的 join() 产生反斜杠，统一成正斜杠再判断；否则 locales 在
  // 本机会被算进「待翻译中文」，同一提交在 Linux CI 与本机得出两个数。
  const normalized = file.replace(/\\/g, '/')
  return !normalized.includes('/locales/') && !/\.spec\.ts$/.test(normalized)
})

let total = 0
const perFile = {}
for (const file of files) {
  const count = countHan(readFileSync(file, 'utf8'))
  if (count) {
    total += count
    perFile[file.replace(ROOT + '\\', '').replace(ROOT + '/', '')] = count
  }
}

const baseline = existsSync(BASELINE) ? JSON.parse(readFileSync(BASELINE, 'utf8')) : null

if (process.argv.includes('--write')) {
  writeFileSync(
    BASELINE,
    JSON.stringify({ note: '非注释中文汉字数基线；只允许下降', total, files: Object.keys(perFile).length }, null, 2) + '\n',
    'utf8',
  )
  console.log(`已写入基线：${total} 个汉字，分布在 ${Object.keys(perFile).length} 个文件`)
  process.exit(0)
}

if (!baseline) {
  console.error('[FAIL] 缺少 scripts/i18n-baseline.json，先跑 node scripts/i18n-baseline --write')
  process.exit(1)
}

if (total > baseline.total) {
  const worst = Object.entries(perFile)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 5)
    .map(([file, count]) => `  ${count}  ${file}`)
    .join('\n')
  console.error(`[FAIL] 硬编码中文增加：${baseline.total} → ${total}（新页面请用 t()）`)
  console.error(worst)
  process.exit(1)
}

console.log(`[OK] 硬编码中文 ${total}（基线 ${baseline.total}），没有增加`)
