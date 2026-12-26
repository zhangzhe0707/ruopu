import { describe, expect, it } from 'vitest'
import { DICTIONARIES, errorText, localeKeys, t } from '@/locales'

describe('i18n', () => {
  it('所有词条键非空、值非空且不重复定义', () => {
    const seen = new Set<string>()
    let duplicates = 0
    for (const dict of Object.values(DICTIONARIES)) {
      for (const [key, value] of Object.entries(dict)) {
        expect(key.trim().length).toBeGreaterThan(0)
        expect(String(value).trim().length).toBeGreaterThan(0)
        if (seen.has(key)) duplicates += 1
        seen.add(key)
      }
    }
    expect(duplicates).toBe(0)
    expect(localeKeys().length).toBeGreaterThanOrEqual(80)
  })

  it('缺键时回退键名而不是抛错', () => {
    expect(t('not.exists.key')).toBe('not.exists.key')
  })

  it('支持占位符替换，缺参数时保留原样', () => {
    expect(t('common.save')).toBe('保存')
    expect(t('error.forbidden')).toBe('没有权限执行这个操作')
    expect(errorText('quota_exceeded')).toContain('配额')
    expect(errorText('unknown_code')).toBe('')
  })
})
