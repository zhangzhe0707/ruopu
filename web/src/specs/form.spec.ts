import { afterEach, describe, expect, it } from 'vitest'
import { checkRule, validateAll } from '@/lib/validate'
import { fieldFromError, focusField, useForm } from '@/lib/form'

/** 造一个 axios 风格的错误对象：`isAxiosError` 是 axios 判定分支的唯一依据 */
function axiosError(status: number, data: unknown) {
  return Object.assign(new Error('request failed'), {
    isAxiosError: true,
    response: { status, data },
  })
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('checkRule · length', () => {
  it('max 拦超长，min 只在填了内容时生效', () => {
    expect(checkRule('abcdef', { kind: 'length', max: 4 })).toContain('不能超过 4')
    expect(checkRule('abc', { kind: 'length', min: 5 })).toContain('至少 5')
    // 空值交给 required 报错，length 不重复报
    expect(checkRule('', { kind: 'length', min: 5 })).toBe('')
    expect(checkRule('key.tool-1', { kind: 'pattern', re: /^[A-Za-z0-9._-]+$/ })).toBe('')
  })
})

describe('validateAll', () => {
  it('一次列出所有非法字段，first 按 schema 顺序取第一个', () => {
    const result = validateAll(
      { email: 'nope', password: '123' },
      {
        email: [{ kind: 'required', label: '邮箱' }, { kind: 'email' }],
        password: [{ kind: 'length', min: 8, message: '初始密码至少 8 位' }],
      },
    )
    expect(result.errors.email).toBe('邮箱格式不正确')
    expect(result.errors.password).toBe('初始密码至少 8 位')
    expect(result.first).toBe('email')
  })

  it('全部合法时 first 为空串', () => {
    const result = validateAll({ email: 'a@b.co' }, { email: [{ kind: 'email' }] })
    expect(result.first).toBe('')
    expect(result.errors).toEqual({})
  })
})

describe('fieldFromError', () => {
  it('业务校验的 detail.field 优先', () => {
    const hit = fieldFromError(
      axiosError(422, { error: { code: 'validation_error', message: '地址不合法', detail: { field: 'base_url' } } }),
    )
    expect(hit).toEqual({ field: 'base_url', message: '地址不合法' })
  })

  it('FastAPI 的 loc 数组取最后一个非 body 段', () => {
    const hit = fieldFromError(
      axiosError(422, { detail: [{ loc: ['body', 'seat_limit'], msg: 'Input should be a valid integer' }] }),
    )
    expect(hit).toEqual({ field: 'seat_limit', message: 'Input should be a valid integer' })
  })

  it('Pydantic 的英文 msg 按 type 换成中文，认不出的类型保留原文', () => {
    const typed = (type: string, msg: string) =>
      fieldFromError(axiosError(422, { detail: [{ type, loc: ['body', 'rpm_limit'], msg }] }))

    expect(typed('int_parsing', 'Input should be a valid integer, unable to parse string')).toEqual({
      field: 'rpm_limit',
      message: '需要数字',
    })
    expect(typed('missing', 'Field required')?.message).toBe('该项必填')
    expect(typed('string_type', 'Input should be a valid string')?.message).toBe('需要文本')
    // 自定义校验器抛的 ValueError 没有已知 type，原文照旧
    expect(typed('value_error', 'base_url 必须是 http(s) 地址')?.message).toBe('base_url 必须是 http(s) 地址')
  })

  it('认不出的结构返回 null，交给顶部横条', () => {
    expect(fieldFromError(axiosError(409, { error: { code: 'conflict', message: '已存在' } }))).toBeNull()
    expect(fieldFromError(new Error('boom'))).toBeNull()
    expect(fieldFromError(null)).toBeNull()
  })
})

describe('useForm', () => {
  it('校验失败时写入错误并聚焦第一个非法控件', () => {
    document.body.innerHTML = `
      <div data-field="email"><input id="email" /></div>
      <div data-field="password"><input id="password" /></div>
    `
    const form = useForm()
    const ok = form.check(
      { email: '', password: '' },
      { email: [{ kind: 'required', label: '邮箱' }], password: [{ kind: 'required', label: '密码' }] },
    )
    expect(ok).toBe(false)
    expect(form.errors.password).toBe('请填写密码')
    expect(document.activeElement?.id).toBe('email')
  })

  it('提交成功后清空错误；422 能落到字段', () => {
    document.body.innerHTML = '<div data-field="name"><input id="name" /></div>'
    const form = useForm()
    form.accept(axiosError(422, { detail: [{ loc: ['body', 'name'], msg: '名称太短' }] }))
    expect(form.errors.name).toBe('名称太短')
    form.clear()
    expect(form.errors.name).toBeUndefined()
  })

  it('focusField 找不到字段时安静返回 false', () => {
    expect(focusField('missing')).toBe(false)
  })
})
