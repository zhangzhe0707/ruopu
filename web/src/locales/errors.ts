/**
 * 错误码 → 文案。
 *
 * 后端 `core/errors.py` 固定了 8 个业务码（基类 + 7 个子类）。前端只做
 * 「码 → 一句人话」的兜底，后端给的 `message` 已经可读，优先展示原文，
 * 这里只在拿不到 message 时使用。
 */
export default {
  'error.bad_request': '请求参数有误',
  'error.unauthorized': '请先登录',
  'error.forbidden': '没有权限执行这个操作',
  'error.not_found': '对象不存在或已被删除',
  'error.conflict': '对象已存在或状态冲突',
  'error.validation_failed': '校验未通过，请检查输入',
  'error.quota_exceeded': '已超出配额',
  'error.internal_error': '服务端出错了，请稍后重试',
} as const
