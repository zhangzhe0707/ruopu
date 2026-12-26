/**
 * 主导航的单一来源：顶部横向导航、「更多」下拉、命令面板与序列键都从这里派生，
 * 避免「导航加了入口、命令面板没有」这类漂移。
 *
 * 结构按使用方式划分：
 * - NAV_PRIMARY：每天都在用的五个入口，常驻在顶部导航行；
 * - NAV_MORE：偶尔调整的配置入口，收进「更多」；
 * - NAV_ALERTS：需要你处理的事，用顶部的计数入口直达，不占导航位。
 */

export interface NavItem {
  path: string
  label: string
  hint: string
  icon: string
  /** 序列键：先按 g，再按这里的键；不是 ⌘/Ctrl 组合键 */
  shortcut?: string
  /** 仅管理员可见的入口 */
  adminOnly?: boolean
}

export const NAV_PRIMARY: NavItem[] = [
  { path: '/', label: '首页', hint: '今天要处理的事与最近结果', icon: 'dashboard', shortcut: '1' },
  { path: '/tasks', label: '任务', hint: '全部任务的进展与结果', icon: 'chat', shortcut: '2' },
  { path: '/knowledge', label: '知识库', hint: '上传资料并核对引用', icon: 'knowledge', shortcut: '3' },
  { path: '/skills', label: '能力', hint: '可用的工具与需要确认的调用', icon: 'skills', shortcut: '4' },
  { path: '/workflows', label: '工作流', hint: '把多步任务串起来', icon: 'workflows', shortcut: '5' },
]

export const NAV_MORE: NavItem[] = [
  { path: '/schedules', label: '定时执行', hint: '按计划自动运行', icon: 'schedules', shortcut: '6' },
  { path: '/data-sources', label: '数据源', hint: '接入文件、库表、系统与网页', icon: 'sources', shortcut: 'S' },
  { path: '/agents', label: '智能体', hint: '角色、计划与协同分派', icon: 'admin', shortcut: 'G' },
  { path: '/models', label: '模型接入', hint: '接入自己的模型端点', icon: 'models', shortcut: 'M' },
  { path: '/api-keys', label: '接入密钥', hint: '签发与停用外部接入密钥', icon: 'keys', shortcut: 'K' },
  { path: '/diagnostics', label: '连接诊断', hint: '探活与直连对照', icon: 'diagnostics', shortcut: 'D' },
  { path: '/usage', label: '用量与费用', hint: '消耗、额度与费用', icon: 'usage', shortcut: '7' },
  { path: '/usage/cost', label: '成本与账单', hint: '分摊、账单、预算与对账', icon: 'usage', shortcut: 'B' },
  { path: '/observability', label: '运行观测', hint: '检索、用量、告警与日志', icon: 'diagnostics', shortcut: 'O' },
  { path: '/audit', label: '操作记录', hint: '谁在什么时候做了什么', icon: 'audit', shortcut: '8', adminOnly: true },
  { path: '/admin', label: '团队设置', hint: '成员、角色与团队信息', icon: 'admin', shortcut: '9', adminOnly: true },
  { path: '/admin/identity', label: '组织与身份', hint: '部门、角色、单点登录与配置', icon: 'admin', shortcut: 'I', adminOnly: true },
  { path: '/developers', label: '开发者', hint: 'SDK、事件订阅、沙箱与应用', icon: 'keys', shortcut: 'V' },
  { path: '/workflows/tasks', label: '流程待办', hint: '人工任务、会签与升级', icon: 'approvals', shortcut: 'T' },
]

/** 待处理入口：不占导航位，用顶部的计数按钮直达。 */
export const NAV_ALERTS: NavItem[] = [
  { path: '/approvals', label: '等你确认', hint: '高风险调用等待你确认', icon: 'approvals', shortcut: 'A' },
]

/** 全量条目：命令面板与序列键使用，权限过滤在调用方完成。 */
export const NAV_ITEMS: NavItem[] = [...NAV_PRIMARY, ...NAV_MORE, ...NAV_ALERTS]

function visible(items: NavItem[], isAdmin: boolean): NavItem[] {
  return items.filter((item) => !item.adminOnly || isAdmin)
}

export function visiblePrimary(isAdmin: boolean): NavItem[] {
  return visible(NAV_PRIMARY, isAdmin)
}

export function visibleMore(isAdmin: boolean): NavItem[] {
  return visible(NAV_MORE, isAdmin)
}

export function visibleItems(isAdmin: boolean): NavItem[] {
  return visible(NAV_ITEMS, isAdmin)
}

export const ALERTS_ITEM = NAV_ALERTS[0]
