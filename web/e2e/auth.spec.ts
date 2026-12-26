import { expect, test } from '@playwright/test'
import { provision } from './helpers'

/**
 * 路径 1：登录空提交 → 提示可见 → 错误口令回到后端中文提示。
 *
 * 选它的原因：E3 校验一致化改的就是这条链路。前端校验与后端 401 文案
 * 之前各说各话，现在两段都必须是中文、都能被看到。
 */
test('登录：空提交与错误口令都给出中文提示', async ({ page }) => {
  const account = await provision()

  await page.goto('/#/login')
  await page.getByRole('button', { name: /^登录/ }).click()
  await expect(page.getByRole('alert')).toContainText('请填写邮箱与密码')

  await page.getByLabel('邮箱').fill(account.email)
  await page.getByLabel('密码').fill('wrong-password-2026')
  await page.getByRole('button', { name: /^登录/ }).click()

  // 后端 401 的中文原样展示，不被前端包成 String(val)
  await expect(page.getByRole('alert')).toContainText('邮箱或密码不正确')
  await expect(page).toHaveURL(/\/login/)
})
