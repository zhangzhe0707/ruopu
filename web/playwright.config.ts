import { defineConfig, devices } from '@playwright/test'

/**
 * 交互验收（不是截图验收）。
 *
 * 分工：`scripts/visual_regression.py` 验「长得一样」，这里验「点得通」。
 * 两者刻意不合并——混在一起失败时分不清是视觉回退还是交互坏了。
 *
 * 为什么不进默认 CI：需要真实后端、真实登录态、可写数据库，跑一次约一分钟。
 * 放进流水线只会被人注释掉，所以单独一条 `bash scripts/e2e_ui.sh`，
 * 发版前与 UI 大改后手动跑。
 *
 * 浏览器默认用系统 Edge（channel: msedge），不下载 Chromium：
 * 离线交付形态下省掉 200MB 下载，也和现有视觉回归用同一套渲染。
 * CI 的 ubuntu 机器没有 Edge，用 E2E_CHANNEL= 显式清空通道，
 * 切到 Playwright 自带的 Chromium（需先 `npx playwright install chromium`）。
 */
const channel = process.env.E2E_CHANNEL === undefined ? 'msedge' : process.env.E2E_CHANNEL || ''
const desktop = channel === 'msedge' ? devices['Desktop Edge'] : devices['Desktop Chrome']
const channelUse = channel ? { channel } : {}

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: process.env.E2E_WEB_URL || 'http://127.0.0.1:5173',
    headless: true,
    viewport: { width: 1440, height: 900 },
    trace: 'off',
    screenshot: 'only-on-failure',
    ...channelUse,
  },
  projects: [
    {
      name: channel === 'msedge' ? 'edge' : 'chromium',
      // Desktop Edge 的设备描述自带 channel: msedge，换 Chromium 时要把它摘掉
      use: { ...desktop, ...(channel ? {} : { channel: undefined }) },
    },
  ],
})
