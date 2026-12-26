/**
 * 主题：浅色纸面为默认，深色可选，选择写入 localStorage 并持久化。
 *
 * 主题通过 <html data-theme="light|dark"> 生效：:root 即浅色，
 * [data-theme="dark"] 覆盖为深色。组件不感知主题，只引用语义变量。
 */

export type ThemeName = 'dark' | 'light'

export const THEME_KEY = 'ruopu.theme'
export const DEFAULT_THEME: ThemeName = 'light'

function storage(): Storage | null {
  try {
    return typeof window === 'object' && window.localStorage ? window.localStorage : null
  } catch {
    return null
  }
}

export function readTheme(): ThemeName {
  const store = storage()
  const saved = store ? store.getItem(THEME_KEY) : null
  return saved === 'dark' ? 'dark' : 'light'
}

export function applyTheme(theme: ThemeName): ThemeName {
  const next: ThemeName = theme === 'dark' ? 'dark' : 'light'
  if (typeof document === 'object' && document.documentElement) {
    document.documentElement.dataset.theme = next
    document.documentElement.style.colorScheme = next
  }
  const store = storage()
  if (store) {
    try {
      store.setItem(THEME_KEY, next)
    } catch {
      /* 隐私模式下写入失败不应影响界面 */
    }
  }
  return next
}

export function initTheme(): ThemeName {
  return applyTheme(readTheme())
}

export function toggleTheme(current?: ThemeName): ThemeName {
  const from = current ?? readTheme()
  return applyTheme(from === 'dark' ? 'light' : 'dark')
}

export function themeLabel(theme: ThemeName): string {
  return theme === 'dark' ? '深色' : '浅色'
}
