/**
 * 下拉选项的取值契约（DEF-05 回归）。
 *
 * reka-ui 的 SelectItem 明确拒绝空字符串 value——空值在受控 Select 里被当作
 * 「清除选择」，会抛运行时错误。这类问题类型检查和构建都发现不了，只能在
 * 源码层面立规矩：需要表达「什么都不选」时用哨兵值，提交前再映射回空。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..')

function walk(dir: string, files: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) {
      if (name === 'node_modules' || name === 'dist') continue
      walk(full, files)
    } else if (name.endsWith('.vue') || name.endsWith('.ts')) {
      files.push(full)
    }
  }
  return files
}

describe('下拉选项取值', () => {
  it('web/src 与 design/ui 没有 value 为空串的选项', () => {
    const sources = [...walk(join(ROOT, 'src')), ...walk(join(ROOT, '..', 'design', 'ui'))]
    // 只看「选项」这种带 label 的对象；普通表单字段用空串初始值是合法的。
    const offenders = sources.filter((file) =>
      /label:\s*[^,}]*,\s*value:\s*''/.test(readFileSync(file, 'utf8')),
    )
    expect(offenders).toEqual([])
  })

  it('「无上级」用哨兵值，提交时映射回空串', () => {
    const source = readFileSync(join(ROOT, 'src/views/IdentityAdminView.vue'), 'utf8')
    expect(source).toContain("const NO_PARENT = '__none__'")
    expect(source).toContain("value: NO_PARENT")
    expect(source).toContain("deptForm.parent_id === NO_PARENT ? '' : deptForm.parent_id")
  })
})
