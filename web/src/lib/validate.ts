/**
 * 表单校验的单一来源。
 *
 * 解决的问题：九张配置页各自手写「必填 / 邮箱 / 端口 / URL」判断，同一件事
 * 有三种说法，而且多数只在输入时才报错，用户点提交后仍不知道还有几处没填。
 *
 * 这里只做纯函数校验，不碰 DOM 也不发请求：
 * - 后端 422 仍是最终裁决，文案直接展示，不二次改写；
 * - 不做实时远程校验（邮箱是否已存在属于提交后的 409）；
 * - 规则与后端同口径，例如 `base_url` 必须以 http(s) 开头
 *   （`backend/app/services/tenant_models.py` 的校验）。
 */

import { t } from '@/locales'

export interface FieldRule {
  /** 规则名，出错时便于在日志里定位是哪一条 */
  kind: 'required' | 'email' | 'url' | 'number' | 'length' | 'pattern'
  min?: number
  max?: number
  integer?: boolean
  message?: string
  re?: RegExp
  schemes?: string[]
  label?: string
}

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  return false
}

export function checkRule(value: unknown, rule: FieldRule): string {
  const label = rule.label || t('form.thisField')
  switch (rule.kind) {
    case 'required':
      return isEmpty(value) ? rule.message || t('form.required', { field: label }) : ''
    case 'email':
      if (isEmpty(value)) return ''
      return EMAIL.test(String(value)) ? '' : rule.message || t('form.email')
    case 'url': {
      if (isEmpty(value)) return ''
      const schemes = rule.schemes ?? ['http', 'https']
      const text = String(value)
      if (!schemes.some((scheme) => text.startsWith(`${scheme}://`))) {
        return rule.message || t('form.url', { schemes: schemes.map((s) => `${s}://`).join(' 或 ') })
      }
      return ''
    }
    case 'number': {
      if (isEmpty(value)) return ''
      const num = Number(value)
      if (!Number.isFinite(num)) return rule.message || t('form.number')
      if (rule.integer && !Number.isInteger(num)) return rule.message || t('form.integer')
      const min = rule.min ?? Number.NEGATIVE_INFINITY
      const max = rule.max ?? Number.POSITIVE_INFINITY
      if (num < min || num > max) {
        return rule.message || t('form.range', { min: rule.min ?? '不限', max: rule.max ?? '不限' })
      }
      return ''
    }
    case 'length': {
      if (isEmpty(value)) return ''
      const min = rule.min ?? 0
      const max = rule.max ?? 200
      const size = String(value).trim().length
      // min 只在「填了内容」时生效：必填是另一条规则的事，这里不替它报错
      if (min > 0 && size < min) return rule.message || t('form.min', { min })
      return size > max ? rule.message || t('form.max', { max }) : ''
    }
    case 'pattern': {
      if (isEmpty(value)) return ''
      if (!rule.re) return ''
      return rule.re.test(String(value)) ? '' : rule.message || t('form.pattern')
    }
    default:
      return ''
  }
}

export type FormSchema<T extends Record<string, unknown>> = {
  [K in keyof T]?: FieldRule[]
}

export interface FormErrors {
  errors: Partial<Record<string, string>>
  /** 第一处非法字段名：调用方据此聚焦，顺序与 schema 声明一致 */
  first: string
}

/**
 * 全量校验，而不是「改一个验一个」：点提交时把所有问题一次列出来，
 * 用户不用来回试。返回的 `first` 用于聚焦。
 */
export function validateAll<T extends Record<string, unknown>>(values: T, schema: FormSchema<T>): FormErrors {
  const errors: Record<string, string> = {}
  let first = ''
  for (const key of Object.keys(schema) as (keyof T)[]) {
    const list = schema[key] || []
    for (const rule of list) {
      const message = checkRule(values[key], rule)
      if (message) {
        errors[String(key)] = message
        if (!first) first = String(key)
        break
      }
    }
  }
  return { errors, first }
}
