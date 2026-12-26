/**
 * 最小 cron 校验：标准 5 段（分 时 日 月 周）。
 * 只做前端即时提示，最终以后端计算的下次执行时间为准。
 */
export interface CronCheck {
  ok: boolean
  message: string
  fields?: string[]
}

const RANGES: [number, number][] = [
  [0, 59],
  [0, 23],
  [1, 31],
  [1, 12],
  [0, 6],
]

const NAMES = ['分', '时', '日', '月', '周']

function checkNumber(raw: string, low: number, high: number): boolean {
  if (!/^\d+$/.test(raw)) return false
  const value = Number(raw)
  return value >= low && value <= high
}

function checkField(token: string, index: number): boolean {
  const [low, high] = RANGES[index]
  for (const part of token.split(',')) {
    if (!part) return false
    const [range, step] = part.split('/')
    if (step !== undefined && !checkNumber(step, 1, high)) return false
    if (range === '*') continue
    if (range.includes('-')) {
      const [from, to] = range.split('-')
      if (!checkNumber(from, low, high) || !checkNumber(to, low, high)) return false
      if (Number(from) > Number(to)) return false
      continue
    }
    if (!checkNumber(range, low, high)) return false
  }
  return true
}

export function checkCron(expression: string): CronCheck {
  const value = expression.trim().replace(/\s+/g, ' ')
  if (!value) return { ok: false, message: 'cron 不能为空' }
  const fields = value.split(' ')
  if (fields.length !== 5) {
    return { ok: false, message: `需要 5 段（分 时 日 月 周），当前 ${fields.length} 段` }
  }
  for (let index = 0; index < fields.length; index += 1) {
    if (!checkField(fields[index], index)) {
      return { ok: false, message: `${NAMES[index]}字段不合法：${fields[index]}` }
    }
  }
  return { ok: true, message: '格式合法', fields }
}
