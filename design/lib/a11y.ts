/**
 * 表单无障碍的上下文契约。
 *
 * 解决的问题：`LField` 渲染的是**旁挂**的标签与错误文本（label 是它自己的
 * `<span>`，输入框是 slot 里的子组件），两者在 DOM 上没有关联。于是 168 个
 * 字段对读屏软件来说全是「未命名编辑框」，出错时也听不到原因。
 *
 * 做法：由 `LField` 生成 id 并 provide，子控件（LInput/LSelect/LTextarea/
 * LDatePicker）inject 后把 `aria-labelledby`、`aria-describedby`、
 * `aria-invalid`、`aria-required` 挂到**真正获得焦点的那一个元素**上。
 *
 * 为什么不用 `useId()`：package.json 声明 `vue ^3.4.38`，而 `useId` 是 3.5 才
 * 有的。这里用模块内自增计数器，代价是同页多次挂载序号会递增（无影响），
 * 换来的是在 3.4 上也能跑。
 */

import { inject, type InjectionKey } from 'vue'

export interface FieldA11y {
  /** 子控件应使用的 id（调用方显式传 id 时以传参为准） */
  readonly controlId: string
  /** 标签元素 id，用于 aria-labelledby */
  readonly labelId: string
  /** 提示/错误元素 id；没有提示也没有错误时为 undefined */
  readonly describedById: string | undefined
  /** 当前是否处于校验失败状态 */
  readonly invalid: boolean
  /** 是否必填（用于 aria-required，不用原生 required：避免浏览器气泡与自研提示打架） */
  readonly required: boolean
}

export const FIELD_A11Y: InjectionKey<FieldA11y> = Symbol('ruopu.fieldA11y')

let seq = 0

/** 生成页面内唯一的字段 id。前缀只为排障时可读，不参与语义。 */
export function nextFieldId(prefix = 'lf'): string {
  seq += 1
  return `${prefix}-${seq}`
}

/** 子控件取字段上下文；不放在 LField 内时返回 undefined，行为与改造前一致。 */
export function useFieldA11y(): FieldA11y | undefined {
  return inject(FIELD_A11Y, undefined)
}

/**
 * 把字段上下文换算成要挂到控件上的属性。
 *
 * 显式传入的 id 优先：有些页面用 `id` 做 label 的 `for`，不能被打断。
 * `aria-invalid` 只在校验失败时输出 'true'——无障碍规范要求不出现 "false"
 * 字符串，否则部分读屏器会把它读成「无效」。
 */
export function controlA11yAttrs(
  field: FieldA11y | undefined,
  options: { id?: string; invalid?: boolean } = {},
): Record<string, string> {
  const out: Record<string, string> = {}
  const id = options.id || field?.controlId
  if (id) out.id = id
  if (field?.labelId) out['aria-labelledby'] = field.labelId
  if (field?.describedById) out['aria-describedby'] = field.describedById
  if (field?.required) out['aria-required'] = 'true'
  if (options.invalid || field?.invalid) out['aria-invalid'] = 'true'
  return out
}
