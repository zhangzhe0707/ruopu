import { describe, expect, it } from 'vitest'
import { FIELD_MAPPING, channelLabel, fieldLabel, roleLabel, statusLabel } from './labels'

describe('labels', () => {
  it('对照表每一项都能映射', () => {
    for (const [from, to] of Object.entries(FIELD_MAPPING)) {
      expect(fieldLabel(from)).toBe(to)
    }
  })

  it('新的业务词不会被再次改写', () => {
    expect(fieldLabel('任务编号')).toBe('任务编号')
    expect(fieldLabel('模型来源')).toBe('模型来源')
  })

  it('未知术语原样返回', () => {
    expect(fieldLabel('未知术语')).toBe('未知术语')
  })

  it('任务状态映射与未知兜底', () => {
    expect(statusLabel('active')).toBe('进行中')
    expect(statusLabel('awaiting_approval')).toBe('等你确认')
    expect(statusLabel('failed')).toBe('失败')
    expect(statusLabel('closed')).toBe('已完成')
    expect(statusLabel('weird')).toBe('weird')
  })

  it('模型来源映射与未知兜底', () => {
    expect(channelLabel('dsh')).toBe('DSH 内核')
    expect(channelLabel('stub')).toBe('备用通道')
    expect(channelLabel('fallback')).toBe('备用回答')
    expect(channelLabel('other')).toBe('other')
  })

  it('角色映射与未知兜底', () => {
    expect(roleLabel('user')).toBe('你')
    expect(roleLabel('assistant')).toBe('Agent')
    expect(roleLabel('auditor')).toBe('auditor')
  })
})
