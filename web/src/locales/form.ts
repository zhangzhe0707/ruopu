/**
 * 表单校验与字段级提示。
 *
 * 集中在一处的原因：同一句「请填写 X」此前在九个页面各写了一遍，改文案要改九处，
 * 而且无法保证与后端提示同口径。规则在 `lib/validate.ts`，文案在这里。
 */
export default {
  'form.required': '请填写{field}',
  'form.email': '邮箱格式不正确',
  'form.url': '必须以 {schemes} 开头',
  'form.number': '请输入数字',
  'form.integer': '必须是整数',
  'form.range': '需在 {min}–{max} 之间',
  'form.min': '至少 {min} 个字符',
  'form.max': '不能超过 {max} 个字符',
  'form.pattern': '格式不符合要求',
  'form.thisField': '该项',
  'form.passwordMin': '初始密码至少 8 位',
  'form.keyFormat': '键只能包含字母、数字、点、下划线与短横线',
  'form.roleKeyFormat': '角色标识只能包含字母、数字、点、下划线与短横线',
  'form.agentKeyFormat': '标识需小写字母开头，只含字母、数字、点、下划线与短横线',
  'form.configKeyFormat': '配置项只能包含字母、数字、点与下划线',
  'form.stepAgent': '请选择这一步由哪个智能体执行',
  'form.stepInstruction': '该节点需要填写指令',
  'form.cronFormat': '需要 5 段：分 时 日 月 周',
  'form.retriesRange': '重试次数需在 0–5 之间',
  'form.timeoutRange': '超时需在 5–900 秒之间',
  'form.dateFormat': '日期格式应为 YYYY-MM-DD',
  'form.dateOrder': '结束日期不能早于开始日期',
  'form.limitPositive': '月度限额需大于 0',
  'form.thresholdRange': '阈值需在 1–100 之间',
  'form.windowRange': '窗口需在 1–365 天之间',
  'form.deltaTokens': '差额 tokens 需为整数（可为负）',
  'form.deltaCost': '差额金额需为数字（可为负）',
  'form.seatRange': '席位需在 1–1000 之间',
  'form.monthQuota': '月额度需为不小于 0 的整数',
  'form.inputPrice': '输入价需为不小于 0 的数字',
  'form.outputPrice': '输出价需为不小于 0 的数字',
  'form.quotaInt': '额度需为不小于 0 的整数',
  'form.evalName': '请填写评测集名称',
  'form.evalFile': '请上传题库文件，或粘贴 JSONL 内容',
  'form.evalCount': '正例题数需在 100–1000 之间',
  'form.issuerUrl': '签发方需是 http(s) 地址',
  // FastAPI 的请求校验（Pydantic）文案是英文，按错误类型换成中文；
  // 认不出的类型仍原样展示后端 msg，不改写作者写下的具体原因
  'form.typeNumber': '需要数字',
  'form.typeText': '需要文本',
  'form.typeBool': '需要是或否',
  'form.typeMissing': '该项必填',
  'form.typeShape': '格式不正确',
} as const
