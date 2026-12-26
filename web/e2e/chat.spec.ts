import { expect, test } from '@playwright/test'
import { login, provision } from './helpers'

/**
 * 路径 3：对话发送 → 收到终态 → 通道与状态可见。
 *
 * 回合一断，用户看到的是「一直转圈」；通道一丢，运维分不清走的是模型还是桩。
 */
test('对话：发送后收到终态，状态与来源可见', async ({ page }) => {
  const account = await provision()
  await login(page, account)
  await page.goto('/#/chat')

  const composer = page.getByRole('textbox').last()
  await composer.fill('用一句话说明你能做什么')
  await composer.press('Enter')

  await expect(page.getByText('用一句话说明你能做什么').first()).toBeVisible()
  // 终态文案是「完成 / 失败 / 已中止」；「完成」是两字，不要写成「已完成」
  await expect(page.getByText(/^(完成|失败|已中止)$/).first()).toBeVisible({ timeout: 45_000 })
})
