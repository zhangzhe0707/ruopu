import type { Router } from 'vue-router'
import router from '@/router'
import { NAV_ITEMS } from '@/navigation'

export type CommandGroup = 'nav' | 'action' | 'session' | 'document' | 'member' | 'approval' | 'model'

export interface CommandContext {
  router: Router
  navigate: (path: string) => void
  logout: () => void
  newChat: () => void
  openSession: (sessionId: string, title: string) => void
  openDocument: (documentId: string, title: string) => void
}

export interface CommandEntry {
  key: string
  label: string
  hint?: string
  group: CommandGroup
  shortcut?: string
  keywords?: string
  run: (context: CommandContext) => void | Promise<void>
}

export interface SessionSummary {
  id: string
  title: string
  message_count?: number
  updated_at?: string
}

export interface DocumentSummary {
  id: string
  title: string
  source_type?: string
  chunk_count?: number
}

export interface MemberSummary {
  id: string
  email: string
  display_name?: string
  role?: string
  status?: string
}

export interface ApprovalSummary {
  id: string
  skill_key: string
  action?: string
  requested_at?: string
}

const RECENT_KEY = 'ruopu.recent'
const RECENT_LIMIT = 6

interface RecentEntry {
  kind: 'session' | 'document'
  id: string
  title: string
  at: number
}

export function readRecents(): RecentEntry[] {
  try {
    const raw = localStorage.getItem(RECENT_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw) as RecentEntry[]
    return Array.isArray(parsed) ? parsed.filter((item) => item && item.id && item.kind) : []
  } catch {
    return []
  }
}

export function rememberRecent(kind: RecentEntry['kind'], id: string, title: string) {
  const rest = readRecents().filter((item) => !(item.kind === kind && item.id === id))
  const next = [{ kind, id, title, at: Date.now() }, ...rest].slice(0, RECENT_LIMIT)
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(next))
  } catch {
    /* 存储不可用时静默降级，不影响导航 */
  }
}

export function buildNavigation(): CommandEntry[] {
  // 与侧栏同源：新增页面只要改 navigation.ts，命令面板自动跟随
  return NAV_ITEMS.map((item) => ({
    key: `go:${item.path}`,
    label: item.label,
    hint: item.hint,
    group: 'nav' as CommandGroup,
    shortcut: item.shortcut,
    keywords: `${item.path} ${item.hint}`,
    run: ({ navigate }) => navigate(item.path),
  }))
}

export function buildActions(): CommandEntry[] {
  return [
    {
      key: 'act:new-chat',
      label: '新建对话',
      hint: '打开空白会话',
      group: 'action',
      keywords: 'new chat session 新会话',
      run: ({ newChat }) => newChat(),
    },
    {
      key: 'act:upload',
      label: '上传知识文档',
      hint: '前往知识库并打开上传',
      group: 'action',
      keywords: 'upload knowledge document 入库',
      run: ({ navigate }) => navigate('/knowledge?upload=1'),
    },
    {
      key: 'act:approvals',
      label: '处理待审批调用',
      hint: '前往技能与审批',
      group: 'action',
      keywords: 'approval pending 审批 高危',
      run: ({ navigate }) => navigate('/skills?tab=approvals'),
    },
    {
      key: 'act:export-audit',
      label: '导出审计 CSV',
      hint: '前往审计页导出',
      group: 'action',
      keywords: 'audit csv export 导出',
      run: ({ navigate }) => navigate('/audit'),
    },
    {
      key: 'act:refresh',
      label: '刷新当前视图',
      hint: '重新拉取本页数据',
      group: 'action',
      keywords: 'reload refresh 刷新',
      run: ({ navigate, router: r }) => {
        const current = r.currentRoute.value
        navigate(`${current.path}?reload=${Date.now()}`)
      },
    },
    {
      key: 'act:logout',
      label: '退出登录',
      hint: '清除本地令牌',
      group: 'action',
      keywords: 'logout signout 退出',
      run: ({ logout }) => logout(),
    },
  ]
}

export function buildSessionCommands(sessions: SessionSummary[]): CommandEntry[] {
  return sessions.slice(0, 8).map((item) => ({
    key: `session:${item.id}`,
    label: item.title || '未命名会话',
    hint: `${item.message_count ?? 0} 条消息`,
    group: 'session' as CommandGroup,
    keywords: `session ${item.id}`,
    run: ({ openSession }) => openSession(item.id, item.title || '未命名会话'),
  }))
}

export function buildDocumentCommands(documents: DocumentSummary[]): CommandEntry[] {
  return documents.slice(0, 8).map((item) => ({
    key: `document:${item.id}`,
    label: item.title || '未命名文档',
    hint: `${item.source_type ?? ''} · ${item.chunk_count ?? 0} 块`,
    group: 'document' as CommandGroup,
    keywords: `document knowledge ${item.id}`,
    run: ({ openDocument }) => openDocument(item.id, item.title || '未命名文档'),
  }))
}

/**
 * 成员、审批、模型三组是「资源直达」：以前要先点进页面再找条目。
 * 只给 admin 渲染成员与模型——无权限时整组消失，而不是点了才 403。
 */
export function buildMemberCommands(members: MemberSummary[]): CommandEntry[] {
  return members
    .filter((item) => item.status !== 'disabled')
    .slice(0, 6)
    .map((item) => ({
      key: `member:${item.id}`,
      label: item.display_name || item.email,
      hint: `${roleText(item.role)} · ${item.email}`,
      group: 'member' as CommandGroup,
      keywords: `member user ${item.email} ${item.id}`,
      run: ({ navigate }) => navigate(`/admin?member=${item.id}`),
    }))
}

function roleText(role?: string): string {
  if (role === 'owner') return '所有者'
  if (role === 'admin') return '管理员'
  if (role === 'member') return '成员'
  return role || '成员'
}

export function buildApprovalCommands(items: ApprovalSummary[]): CommandEntry[] {
  return items.slice(0, 6).map((item) => ({
    key: `approval:${item.id}`,
    label: item.skill_key || '高风险调用',
    hint: `等你确认 · ${item.action || '工具调用'}`,
    group: 'approval' as CommandGroup,
    keywords: `approval pending ${item.id} ${item.skill_key}`,
    run: ({ navigate }) => navigate(`/approvals?focus=${item.id}`),
  }))
}

export function buildModelCommand(model?: string): CommandEntry[] {
  if (!model) return []
  return [
    {
      key: 'model:current',
      label: `当前模型：${model}`,
      hint: '打开模型接入',
      group: 'model' as CommandGroup,
      keywords: `model 模型 ${model}`,
      run: ({ navigate }) => navigate('/models'),
    },
  ]
}

export function buildRecentCommands(
  sessions: SessionSummary[],
  documents: DocumentSummary[],
): CommandEntry[] {
  const recents = readRecents()
  if (recents.length === 0) return []
  const sessionMap = new Map(sessions.map((item) => [item.id, item]))
  const documentMap = new Map(documents.map((item) => [item.id, item]))

  const entries: CommandEntry[] = []
  for (const recent of recents) {
    if (recent.kind === 'session') {
      const found = sessionMap.get(recent.id)
      entries.push({
        key: `recent-session:${recent.id}`,
        label: found?.title || recent.title,
        hint: '最近打开的会话',
        group: 'session',
        keywords: `recent ${recent.id}`,
        run: ({ openSession }) => openSession(recent.id, recent.title),
      })
    } else {
      const found = documentMap.get(recent.id)
      entries.push({
        key: `recent-document:${recent.id}`,
        label: found?.title || recent.title,
        hint: '最近查看的文档',
        group: 'document',
        keywords: `recent ${recent.id}`,
        run: ({ openDocument }) => openDocument(recent.id, recent.title),
      })
    }
  }
  return entries
}

export function buildCommands(
  sessions: SessionSummary[] = [],
  documents: DocumentSummary[] = [],
  resources: {
    members?: MemberSummary[]
    approvals?: ApprovalSummary[]
    model?: string
  } = {},
): CommandEntry[] {
  const base = [
    ...buildNavigation(),
    ...buildActions(),
    ...buildRecentCommands(sessions, documents),
    ...buildSessionCommands(sessions),
    ...buildDocumentCommands(documents),
  ]
  const extra = [
    ...buildMemberCommands(resources.members ?? []),
    ...buildApprovalCommands(resources.approvals ?? []),
    ...buildModelCommand(resources.model),
  ]
  // 同一文档既在「最近」又在「文档」时只保留最近那条：把 `recent-document:x`
  // 与 `document:x` 归一到同一个身份再判重。base 里最近排在文档之前，所以留下的
  // 一定是「最近」那条。导航/动作的 key 不参与归一，不会被误删。
  const seen = new Set<string>()
  return [...base, ...extra].filter((entry) => {
    const ident = entityKey(entry.key)
    if (seen.has(ident)) return false
    seen.add(ident)
    return true
  })
}

function entityKey(key: string): string {
  const index = key.indexOf(':')
  if (index < 0) return key
  const prefix = key.slice(0, index)
  const id = key.slice(index + 1)
  if (prefix === 'recent-document' || prefix === 'document') return `doc:${id}`
  if (prefix === 'recent-session' || prefix === 'session') return `session:${id}`
  return key
}

export function defaultContext(overrides: Partial<CommandContext> = {}): CommandContext {
  return {
    router,
    navigate: (path: string) => {
      void router.push(path)
    },
    logout: () => {},
    newChat: () => {
      void router.push('/chat')
    },
    openSession: (sessionId: string) => {
      void router.push(`/chat/${sessionId}`)
    },
    openDocument: (documentId: string) => {
      void router.push(`/knowledge?doc=${documentId}`)
    },
    ...overrides,
  }
}
