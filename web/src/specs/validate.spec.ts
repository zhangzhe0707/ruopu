import { describe, expect, it } from 'vitest'
import { checkRule, validateAll } from '@/lib/validate'

describe('validate', () => {
  it('必填按字段名生成提示', () => {
    expect(checkRule('', { kind: 'required', label: '名称' })).toBe('请填写名称')
    expect(checkRule('  ', { kind: 'required', label: '名称' })).toBe('请填写名称')
    expect(checkRule('x', { kind: 'required', label: '名称' })).toBe('')
  })

  it('URL 只认 http/https，与后端同口径', () => {
    const rule = { kind: 'url' as const }
    expect(checkRule('https://api.deepseek.com/v1', rule)).toBe('')
    expect(checkRule('api.deepseek.com', rule)).toContain('http://')
    expect(checkRule('ftp://x', rule)).toContain('http://')
  })

  it('数值越界给出区间，整数规则单独判断', () => {
    expect(checkRule('120', { kind: 'number', min: 0, max: 60 })).toContain('0–60')
    expect(checkRule('1.5', { kind: 'number', integer: true })).toBe('必须是整数')
    expect(checkRule('', { kind: 'number', min: 1 })).toBe('')
  })

  it('全量校验返回第一处非法字段，保持 schema 声明顺序', () => {
    const result = validateAll(
      { email: 'bad', name: '' },
      {
        email: [{ kind: 'email' }],
        name: [{ kind: 'required', label: '名称' }],
      },
    )
    expect(result.first).toBe('email')
    expect(result.errors.email).toBe('邮箱格式不正确')
    expect(result.errors.name).toBe('请填写名称')
  })
})
