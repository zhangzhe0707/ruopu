/** 枚举词条：状态、角色、模型来源。与 lib/labels.ts 的映射保持一致。 */
export default {
  'status.running': '进行中',
  'status.completed': '已完成',
  'status.failed': '失败',
  'status.cancelled': '已中止',
  'status.pending': '等待中',
  'status.awaitingApproval': '等你确认',
  'role.owner': '所有者',
  'role.admin': '管理员',
  'role.member': '成员',
  'channel.tenant': '租户模型',
  'channel.platform': '平台模型',
  'channel.dsh': 'DSH 运行时',
  'channel.stub': '备用通道',
  'channel.fallback': '备用通道',
} as const
