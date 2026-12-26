/**
 * 表单一致化的运行时部分：错误定位、后端 422 回填、提交态清理。
 *
 * 规则本身在 `validate.ts`（纯函数，不依赖 Vue 与 axios）；这里补三件页面必须
 * 一致的事：失败后聚焦第一处、把后端 422 的错误落到对应字段、提交成功后清态。
 *
 * 为什么聚焦要靠 `data-field`：`LField` 生成的是随机 id，页面无法在提交时反查
 * 「哪个字段是第一个错的」。字段名是唯一稳定的锚点，所以由 `LField` 渲染
 * `data-field`，这里按名字找控件。
 */
import { reactive } from 'vue'
import axios from 'axios'
import { validateAll, type FormSchema } from '@/lib/validate'
import { t } from '@/locales'

export interface ServerFieldError {
  field: string
  message: string
}

const FOCUSABLE = 'input:not([type="hidden"]), textarea, select, button[role="combobox"], [tabindex]:not([tabindex="-1"])'

/**
 * Pydantic 的 `type` → 中文提示。
 *
 * 实测 `PATCH /admin/tenant {"rpm_limit":"abc"}` 返回
 * `loc:["body","rpm_limit"]`、`msg:"Input should be a valid integer…"`——
 * 字段名对得上，但文案是英文；直接贴给用户是一句没人读的话。
 */
function typeHint(type: unknown, field: string): string | null {
  if (typeof type !== 'string') return null
  if (type === 'missing') return t('form.typeMissing')
  if (/^(int|float|decimal)/.test(type)) return t('form.typeNumber')
  if (type.startsWith('string')) return t('form.typeText')
  if (type.startsWith('bool')) return t('form.typeBool')
  if (/^(list|dict|tuple|set)/.test(type)) return t('form.typeShape')
  void field
  return null
}

/** 聚焦某个字段真正接收键盘的元素，并滚动到可见区域。 */
export function focusField(name: string, root?: ParentNode): boolean {
  if (!name || typeof document === 'undefined') return false
  const scope = root ?? document
  const host = scope.querySelector<HTMLElement>(`[data-field="${name}"]`)
  if (!host) return false
  const target = host.querySelector<HTMLElement>(FOCUSABLE) ?? host
  target.focus()
  host.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  return true
}

/**
 * 从后端错误里取出「哪个字段错了」。
 *
 * 两种来源：业务校验（`{"error":{"message":"…","detail":{"field":"base_url"}}}`）
 * 与 FastAPI 请求校验（`{"detail":[{"loc":["body","email"],"msg":"…"}]}`）。
 * 都不是时返回 null，由调用方落到表单顶部横条。
 */
export function fieldFromError(error: unknown): ServerFieldError | null {
  if (!axios.isAxiosError(error)) return null
  const body = error.response?.data as
    | { error?: { message?: string; detail?: unknown }; detail?: unknown }
    | undefined
  if (!body) return null

  const detail = body.error?.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const record = detail as { field?: unknown; message?: unknown }
    if (typeof record.field === 'string' && record.field) {
      const message =
        typeof record.message === 'string' && record.message
          ? record.message
          : body.error?.message || '该字段不符合要求'
      return { field: record.field, message }
    }
  }

  if (Array.isArray(body.detail) && body.detail.length > 0) {
    const first = body.detail[0] as { loc?: unknown; msg?: unknown; type?: unknown }
    const loc = Array.isArray(first?.loc) ? first.loc : []
    // loc 形如 ["body", "email"]；取最后一个字符串段，跳过 body/query 这类来源标记
    const field = [...loc].reverse().find((part) => typeof part === 'string' && part !== 'body')
    if (typeof field === 'string' && field) {
      const hint = typeHint(first.type, field)
      const raw = typeof first.msg === 'string' ? first.msg : ''
      return { field, message: hint || raw || '该字段不符合要求' }
    }
  }
  return null
}

export interface FormTool {
  /** 字段 → 提示。模板里直接绑定到 `LField` 的 `error` */
  errors: Record<string, string>
  /** 全量校验；失败时写入 errors 并聚焦第一处，返回 false */
  check<T extends Record<string, unknown>>(values: T, schema: FormSchema<T>, root?: ParentNode): boolean
  /** 后端 422：能定位到字段就挂字段并聚焦，否则返回 false 交给顶部横条 */
  accept(error: unknown, root?: ParentNode): boolean
  clear(): void
}

export function useForm(): FormTool {
  const errors = reactive<Record<string, string>>({})

  function clear() {
    for (const key of Object.keys(errors)) delete errors[key]
  }

  return {
    errors,
    clear,
    check(values, schema, root) {
      clear()
      const result = validateAll(values, schema)
      Object.assign(errors, result.errors)
      if (!result.first) return true
      focusField(result.first, root)
      return false
    },
    accept(error, root) {
      const hit = fieldFromError(error)
      if (!hit) return false
      errors[hit.field] = hit.message
      focusField(hit.field, root)
      return true
    },
  }
}
