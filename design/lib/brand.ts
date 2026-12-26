/**
 * 品牌注入：换产品名与主色不改代码。
 *
 * 只允许覆盖一小撮变量（主色四档 + 产品名 + 一句话定位）。白名单之外一律忽略
 * 并在控制台告警——品牌层如果什么都能改，主题审计、对比度与深色覆盖会全部失效，
 * 客户现场就会出现「改了主色，深色模式下字看不见」。
 *
 * 覆盖写进一段 `<style id="ruopu-brand">`，位于 tokens.css 之后；
 * 删掉这段样式即回到默认品牌，不需要重新构建。
 */
import defaults from '../brand.json'

export interface BrandConfig {
  productName?: string
  tagline?: string
  accent?: string
  accentHover?: string
  accentPress?: string
  accentWash?: string
}

export const BRAND_DEFAULTS: Required<BrandConfig> = {
  productName: defaults.productName,
  tagline: defaults.tagline,
  accent: defaults.accent,
  accentHover: defaults.accentHover,
  accentPress: defaults.accentPress,
  accentWash: defaults.accentWash,
}

/** 变量名必须与 tokens.css 对齐；新增一项就要同步主题审计的允许清单。 */
const VAR_MAP: Record<keyof Omit<BrandConfig, 'productName' | 'tagline'>, string> = {
  accent: '--c-accent',
  accentHover: '--c-accent-hover',
  accentPress: '--c-accent-press',
  accentWash: '--c-accent-wash',
}

const HEX = /^#[0-9a-fA-F]{6}$/

export function sanitizeBrand(input: BrandConfig): { css: string; unknown: string[] } {
  const unknown: string[] = []
  const decls: string[] = []
  for (const [key, value] of Object.entries(input)) {
    if (key === 'productName' || key === 'tagline') continue
    const varName = VAR_MAP[key as keyof typeof VAR_MAP]
    if (!varName) {
      unknown.push(key)
      continue
    }
    if (typeof value !== 'string' || !value.trim()) continue
    const valid = value.trim().startsWith('rgba(') || HEX.test(value.trim())
    if (!valid) {
      unknown.push(key)
      continue
    }
    decls.push(`${varName}: ${value.trim()};`)
  }
  return { css: decls.join(' '), unknown }
}

export function applyBrand(input?: BrandConfig): Required<BrandConfig> {
  const merged = { ...BRAND_DEFAULTS, ...(input || {}) }
  const { css, unknown } = sanitizeBrand(merged)
  if (typeof document === 'object') {
    if (unknown.length) {
      // 不抛错：品牌配置坏了不该让整个控制台白屏
      console.warn('[brand] 忽略未在白名单内的键：', unknown.join(', '))
    }
    let style = document.getElementById('ruopu-brand')
    if (!style) {
      style = document.createElement('style')
      style.id = 'ruopu-brand'
      document.head.appendChild(style)
    }
    style.textContent = `:root { ${css} }`
    if (document.title.includes('—')) {
      document.title = `${merged.productName} — ${merged.tagline}`
    }
  }
  return merged
}
