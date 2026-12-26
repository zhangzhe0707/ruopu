/**
 * 词条入口：合并 12 个域文件，提供 `t()`。
 *
 * 设计要点：
 * - 缺键时**回退到键名本身**，不抛错、不白屏——翻译漏了一条不该让页面挂掉；
 * - 只做「中文直出」与「英文占位」两种 locale，英文未翻译时同样回退中文原文；
 * - 不引 vue-i18n：全站只需要取值与插值，引一个框架会多一套响应式与
 *   组件上下文，和现有 `LField` 的 provide 体系打架。
 */
import common from './common'
import appShell from './appShell'
import auth from './auth'
import chat from './chat'
import knowledge from './knowledge'
import capabilities from './capabilities'
import workflow from './workflow'
import usage from './usage'
import admin from './admin'
import enums from './enums'
import errors from './errors'
import misc from './misc'
import form from './form'

export const DICTIONARIES = {
  common,
  appShell,
  auth,
  chat,
  knowledge,
  capabilities,
  workflow,
  usage,
  admin,
  enums,
  errors,
  misc,
  form,
}

export type LocaleName = 'zh-CN' | 'en'
const STORAGE_KEY = 'ruopu.locale'
let current: LocaleName = 'zh-CN'

const MESSAGES: Record<string, string> = Object.assign(
  {},
  ...Object.values(DICTIONARIES).map((dict) => ({ ...dict })),
) as Record<string, string>

export function localeKeys(): string[] {
  return Object.keys(MESSAGES)
}

export function getLocale(): LocaleName {
  return current
}

export function setLocale(name: LocaleName): LocaleName {
  current = name
  try {
    window.localStorage.setItem(STORAGE_KEY, name)
  } catch {
    /* 隐私模式下写不进去，本次会话仍生效 */
  }
  return current
}

export function initLocale(): LocaleName {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (saved === 'en' || saved === 'zh-CN') current = saved
  } catch {
    /* 忽略 */
  }
  return current
}

/** `t('chat.send')`；`t('chat.count', { n: 3 })` 里 `{n}` 会被替换。 */
export function t(key: string, params?: Record<string, string | number>): string {
  const template = MESSAGES[key]
  if (template === undefined) {
    if (import.meta.env.DEV) console.warn(`[i18n] 缺词条：${key}`)
    return key
  }
  if (!params) return template
  return template.replace(/\{(\w+)\}/g, (_, name: string) =>
    params[name] === undefined ? `{${name}}` : String(params[name]),
  )
}

/** 后端业务码 → 文案；未知码返回空串，由调用方决定是否展示原文。 */
export function errorText(code?: string): string {
  if (!code) return ''
  return MESSAGES[`error.${code}`] || ''
}
