/** 运营台用到的纯函数，便于单测，不在组件里散落判断。 */

export interface TenantRow {
  id: string
  slug: string
  name: string
  plan: string
  status: string
  is_dedicated: boolean
  seat_limit: number
  monthly_token_limit: number
  rpm_limit: number
  created_at: string
  members: number
  documents: number
  tokens_30d: number
}

export interface TenantListResponse {
  items: TenantRow[]
  total: number
  page: number
  page_size: number
}

export interface TenantDetail extends TenantRow {
  sessions: number
  pending_approvals: number
  last_session_at: string | null
  roles: Record<string, number>
  is_ops_tenant: boolean
}

export type LampTone = 'ok' | 'warn' | 'fault' | 'off'

export function statusLabel(status: string): { text: string; tone: LampTone } {
  if (status === 'active') return { text: '运行中', tone: 'ok' }
  if (status === 'suspended') return { text: '已停用', tone: 'fault' }
  return { text: status || '未知', tone: 'off' }
}

export function planLabel(plan: string): string {
  const map: Record<string, string> = { standard: '标准', enterprise: '企业', internal: '内部' }
  return map[plan] || plan || '—'
}

export function summarize(rows: TenantRow[]): { total: number; active: number; suspended: number } {
  return {
    total: rows.length,
    active: rows.filter((row) => row.status === 'active').length,
    suspended: rows.filter((row) => row.status === 'suspended').length,
  }
}
