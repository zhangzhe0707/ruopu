import { describe, expect, it } from 'vitest'
import { checkCron } from './cron'

describe('checkCron', () => {
  it('接受标准 5 段表达式', () => {
    expect(checkCron('0 9 * * 1-5').ok).toBe(true)
    expect(checkCron('*/15 0 1,15 * *').ok).toBe(true)
  })

  it('拒绝段数不对的表达式', () => {
    const result = checkCron('0 9 * *')
    expect(result.ok).toBe(false)
    expect(result.message).toContain('5 段')
  })

  it('拒绝越界数值并指出字段', () => {
    const result = checkCron('0 9 32 * *')
    expect(result.ok).toBe(false)
    expect(result.message).toContain('日字段')
  })

  it('拒绝区间倒置与空表达式', () => {
    expect(checkCron('0 9 * * 5-1').ok).toBe(false)
    expect(checkCron('   ').ok).toBe(false)
  })
})
