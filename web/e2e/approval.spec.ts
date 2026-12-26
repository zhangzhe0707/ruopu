import { expect, test } from '@playwright/test'
import { api, login, provision } from './helpers'

/**
 * 路径 4：高风险工具 → 待审批 → 批准后执行。
 *
 * 权限链路断了就是事故：要么高风险被直接执行，要么批准后不生效。
 */
test('审批：高风险工具挂起，批准后消失并留痕', async ({ page }) => {
  const account = await provision()
  const key = `e2e_danger_${Date.now()}`
  const name = `e2e 高危动作 ${key.slice(-4)}`

  await api.post('/skills', { key, name, kind: 'tool', risk_level: 'high', handler: 'echo' }, account.token)
  const invoked = await api.post(`/skills/${key}/invoke`, { arguments: { note: 'e2e' } }, account.token)
  expect(invoked.status).toBe('pending_approval')

  await login(page, account)
  await page.goto('/#/approvals')
  await expect(page.getByText(name).first()).toBeVisible()

  await page.getByRole('checkbox').first().check()
  await page.getByRole('button', { name: /批准所选/ }).click()

  const confirm = page.getByRole('button', { name: /确认|确定/ }).first()
  if (await confirm.isVisible().catch(() => false)) await confirm.click()

  await expect(page.getByText(name)).toHaveCount(0, { timeout: 20_000 })
  const approved = await api.get('/approvals?status=approved', account.token)
  expect(approved.length).toBeGreaterThan(0)
})
