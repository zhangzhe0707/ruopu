import { describe, expect, it } from 'vitest'
import { planLabel, statusLabel, summarize, type TenantRow } from './tenants'

function row(id: string, status: string): TenantRow {
  return {
    id,
    slug: id,
    name: id,
    plan: 'standard',
    status,
    is_dedicated: false,
    seat_limit: 20,
    monthly_token_limit: 0,
    rpm_limit: 0,
    created_at: '2026-11-19T00:00:00',
    members: 1,
    documents: 0,
    tokens_30d: 0,
  }
}

describe('ops tenants helpers', () => {
  it('状态映射为中文与灯位语气', () => {
    expect(statusLabel('active')).toEqual({ text: '运行中', tone: 'ok' })
    expect(statusLabel('suspended')).toEqual({ text: '已停用', tone: 'fault' })
    expect(statusLabel('weird').tone).toBe('off')
  })

  it('套餐映射回退到原值', () => {
    expect(planLabel('standard')).toBe('标准')
    expect(planLabel('enterprise')).toBe('企业')
    expect(planLabel('custom')).toBe('custom')
  })

  it('汇总只统计当前页返回的行', () => {
    expect(summarize([row('a', 'active'), row('b', 'suspended'), row('c', 'active')])).toEqual({
      total: 3,
      active: 2,
      suspended: 1,
    })
  })
})
