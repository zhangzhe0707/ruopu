/**
 * 共享设计层入口。web 与 ops-web 通过 `@design` 别名引用。
 *
 * 样式需在应用入口显式导入（按顺序）：
 *   import '@design/styles/fonts.css'
 *   import '@design/styles/tokens.css'
 *   import '@design/styles/base.css'
 */

export * from './lib/theme'
export { dismissToast, notify, toast, useToasts } from './lib/toast'
export type { ToastEntry, ToastTone } from './lib/toast'
