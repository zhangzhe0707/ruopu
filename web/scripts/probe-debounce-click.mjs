/**
 * DEF-09 的浏览器验证：输入后「立刻」点检索按钮，必须发出请求并拿到结果。
 *
 * 判据不是「页面看起来变了」，而是真的观察到 POST /api/knowledge/search：
 * 竞态缺陷的表现正是「没有请求、也没有反馈」，所以必须抓网络。
 *
 * 用法（需先起后端与前端）：
 *   node web/scripts/probe-debounce-click.mjs
 *   BASE=http://127.0.0.1:5173 E2E_EMAIL=... E2E_PASSWORD=... node ...
 */
import { chromium } from '@playwright/test'

const BASE = process.env.BASE || 'http://127.0.0.1:3000'
const EMAIL = process.env.E2E_EMAIL || 'demo@localhost.local'
const PASSWORD = process.env.E2E_PASSWORD || 'Demo-Passw0rd-2026'

const failures = []
const check = (label, ok, note = '') => {
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${label}${note ? ` — ${note}` : ''}`)
  if (!ok) failures.push(label)
}

const browser = await chromium.launch({ channel: 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
try {
  await page.goto(`${BASE}/#/login`, { waitUntil: 'domcontentloaded' })
  await page.fill('input[type=email]', EMAIL)
  await page.fill('input[type=password]', PASSWORD)
  await Promise.all([
    page.waitForURL((url) => !url.hash.includes('/login'), { timeout: 20000 }),
    page.click('button[type=submit]'),
  ])
  check('登录后进入工作台', true, page.url())

  await page.goto(`${BASE}/#/knowledge`, { waitUntil: 'domcontentloaded' })
  await page.getByRole('tab', { name: '检索' }).click()
  const input = page.getByLabel('知识库检索')
  await input.waitFor({ state: 'visible', timeout: 10000 })

  // 关键：不等待、不暂停，输入完立即点按钮（缺陷复现条件 <300ms）
  await input.fill('预付款比例')
  const searched = page.waitForRequest(
    (req) => req.url().includes('/api/knowledge/search') && req.method() === 'POST',
    { timeout: 5000 },
  )
  await page.getByRole('button', { name: '检索' }).click()
  const request = await searched.catch(() => null)
  check('去抖窗口内点击立即发出检索请求', Boolean(request), request ? 'POST /api/knowledge/search' : '未观察到请求')
  const body = request ? JSON.parse(request.postData() || '{}') : {}
  check('请求体带的是刚输入的词', (body.query || '').includes('预付款'), `query=${body.query || '(空)'}`)

  await page.getByText(/命中|没有命中|无命中|拒答/).first().waitFor({ timeout: 20000 })
  const text = await page.locator('.search__meta, .refuse').first().innerText()
  check('页面给出检索结果反馈', Boolean(text.trim()), text.replace(/\s+/g, ' ').slice(0, 80))
} finally {
  await browser.close()
}

console.log(failures.length ? `\n${failures.length} 项未通过` : '\n全部通过')
process.exit(failures.length ? 1 : 0)
