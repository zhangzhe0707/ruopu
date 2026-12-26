/**
 * 展示层字段映射：把工程术语换成业务语言。
 *
 * 只做展示转换，接口字段名、请求体与业务逻辑一律不变；
 * 未知值原样返回，不抛错、不静默改写。
 */

export const FIELD_MAPPING = {
  运行标识: '任务编号',
  本轮详情: '本次任务',
  待签: '等你确认',
  待审批: '等你确认',
  通道诊断: '连接诊断',
  通道: '模型来源',
  降级: '备用回答',
  技能与工具: '能力',
  编排: '工作流',
  定时任务: '定时执行',
  用量与配额: '用量与费用',
  会话: '任务',
  审计: '操作记录',
  租户设置: '团队设置',
} as const

export type FieldTerm = keyof typeof FIELD_MAPPING

export function fieldLabel(term: string): string {
  return (FIELD_MAPPING as Record<string, string>)[term] ?? term
}

const STATUS: Record<string, string> = {
  active: '进行中',
  pending: '排队中',
  running: '执行中',
  complete: '完成',
  completed: '完成',
  failed: '失败',
  cancelled: '已中止',
  awaiting_approval: '等你确认',
  denied: '已拒绝',
  closed: '已完成',
  ready: '可用',
  indexing: '正在建立索引',
  needs_ocr: '待识别',
}

export function statusLabel(status: string): string {
  return STATUS[status] ?? status
}

const CHANNEL: Record<string, string> = {
  dsh: 'DSH 内核',
  runtime: 'DSH 内核',
  tenant: '自有模型',
  platform: '平台模型',
  stub: '备用通道',
  fallback: '备用回答',
  keyword: '关键词检索',
  semantic: '语义检索',
}

export function channelLabel(channel: string): string {
  return CHANNEL[channel] ?? channel
}

const ROLE: Record<string, string> = {
  user: '你',
  assistant: 'Agent',
  tool: '工具',
  system: '系统',
}

export function roleLabel(role: string): string {
  return ROLE[role] ?? role
}
