import { expect, test } from '@playwright/test'
import { login, provision, seedTask } from './helpers'

/**
 * 路径 2：任务列表筛选 → 行进入任务详情。
 *
 * seedTask 会完整跑完一轮对话，所以这条任务的终态是「已完成」。用例按真实口径验三件事：
 *   1. 「全部」里能看到它；
 *   2. 「进行中」把它排除掉，并给出筛选空态；
 *   3. 「已完成」里能点进任务详情。
 * 旧版在「进行中」下找这条任务，是测试预期与造数口径不一致，不是产品缺陷。
 */
test('任务：筛选可用，行能进入详情', async ({ page }) => {
  const account = await provision()
  const title = `e2e 巡检 ${Date.now()}`
  const sessionId = await seedTask(account, title)

  await login(page, account)
  await page.goto('/#/tasks')

  const row = page.getByRole('button', { name: new RegExp(title) }).first()

  // 1) 默认「全部」：任务在列表里
  await expect(row).toBeVisible()

  // 2)「进行中」：已完成任务被排除，筛选空态给出去向提示
  await page.getByRole('button', { name: /^进行中/ }).click()
  await expect(row).toHaveCount(0)
  await expect(page.getByText('这个筛选下没有任务')).toBeVisible()

  // 3)「已完成」：任务重新出现，点击进入详情
  await page.getByRole('button', { name: /^已完成/ }).click()
  await expect(row).toBeVisible()
  await row.click()

  await expect(page).toHaveURL(new RegExp(`/chat/${sessionId}`))
  await expect(page.getByRole('heading', { level: 1, name: new RegExp(title) })).toBeVisible()
})
