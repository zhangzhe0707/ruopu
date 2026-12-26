#!/usr/bin/env node
/**
 * 视觉回归的单页截图器（供 scripts/visual_regression.py 调用）。
 *
 * 为什么从「Edge 命令行 + --virtual-time-budget」换成 Playwright：
 * 虚拟时间预算会在请求还没回来时就把画面拍下来，首页与对话页偶尔被截成登录页，
 * 于是基线里混进一张完全错误的图，之后每次比对都在拿两张错图互相印证。
 * Playwright 能等到网络空闲再拍，并且 `animations: 'disabled'` 会把 CSS 动画
 * 直接推进到终态——动效改造后不必担心截到中间帧。
 *
 * 用法：
 *   node web/scripts/visual-shot.mjs --token X --next / --out tmp/visual/current/home.png [--theme light]
 */
import { chromium } from 'playwright-core'

function arg(name, fallback = '') {
  const i = process.argv.indexOf(`--${name}`)
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback
}

const base = arg('base', 'http://127.0.0.1:5173')
const token = arg('token')
const next = arg('next', '/')
const out = arg('out')
const theme = arg('theme', 'light')

if (!token || !out) {
  console.error('缺少 --token 或 --out')
  process.exit(2)
}

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const context = await browser.newContext({
  viewport: { width: 1600, height: 1000 },
  deviceScaleFactor: 1,
})
const page = await context.newPage()

// 先写 localStorage，再进应用：路由守卫读的是这里
await page.goto(`${base}/__visual_seed.html?token=${encodeURIComponent(token)}&next=${encodeURIComponent(next)}&theme=${theme}`)
await page.goto(`${base}/#${next}`)
await page.waitForLoadState('networkidle')
// 轮询类页面（对话、工作台）在 networkidle 之后还会补一轮，给一个固定沉降
await page.waitForTimeout(600)

await page.screenshot({ path: out, animations: 'disabled' })
await browser.close()
