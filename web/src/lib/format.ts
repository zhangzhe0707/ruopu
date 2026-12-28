export function num(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return new Intl.NumberFormat('zh-CN').format(Number(value))
}

export function pct(part: number, total: number): string {
  if (!total) return '0%'
  return `${Math.min(100, Math.round((part / total) * 100))}%`
}

export function bytes(value: number | null | undefined): string {
  if (!value) return '—'
  const units = ['B', 'KB', 'MB', 'GB']
  let size = Number(value)
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`
}

/** 金额展示：平台费用是估算值，默认保留到 0.0001 并去掉无意义的尾零。 */
export function money(value: number | null | undefined, currency = 'CNY', digits = 4): string {
  const amount = Number(value ?? 0)
  if (Number.isNaN(amount)) return '—'
  const symbols: Record<string, string> = { CNY: '¥', USD: '$', EUR: '€', JPY: '¥' }
  const prefix = symbols[currency] ?? `${currency} `
  const fixed = amount.toFixed(Math.max(0, Math.min(6, digits))).replace(/\.?0+$/, '')
  return `${prefix}${fixed || '0'}`
}

export function when(value: string | null | undefined): string {
  if (!value) return '—'
  const normalized = value.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(value) ? value : `${value}Z`
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return '—'
  const diff = Date.now() - date.getTime()
  const minute = 60_000
  if (diff >= 0 && diff < minute) return '刚刚'
  if (diff >= 0 && diff < 60 * minute) return `${Math.floor(diff / minute)} 分钟前`
  if (diff >= 0 && diff < 24 * 60 * minute) return `${Math.floor(diff / (60 * minute))} 小时前`
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function clock(value: string | null | undefined): string {
  if (!value) return '—'
  const normalized = value.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(value) ? value : `${value}Z`
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return '—'
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function clamp(value: number, low: number, high: number): number {
  return Math.max(low, Math.min(high, value))
}
