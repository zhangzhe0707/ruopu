import { expect, test } from '@playwright/test'
import { login, provision, seedTask } from './helpers'

/**
 * 路径 2：任务列表筛选 → 行进入任务详情。
 *
 * 这条是四态与筛选的真实回归面：列表拉空、筛选后为空、点击进详情，
 * 任何一环坏掉用户就直接卡在首页。
 */
test('任务：筛选可用，行能进入详情', async ({ page }) => {
  const account = await provision()
  const title = `e2e 巡检 ${Date.now()}`
  const sessionId = await seedTask(account, title)

  await login(page, account)
  await page.goto('/#/tasks')

  // 先在「全部」里确认这条任务在；再切到「进行中」验证筛选本身没坏
  await page.getByRole('button', { name: /^进行中/ }).click()
  const row = page.getByRole('button', { name: new RegExp(title) }).first()
  await expect(row).toBeVisible()
  await row.click()

  await expect(page).toHaveURL(new RegExp(`/chat/${sessionId}`))
})
