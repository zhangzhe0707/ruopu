/** FDE 实施域的纯逻辑：阶段时间轴、出口条件、运行视图与看板口径。
 *  放在这里而不是组件里，是为了能被单测覆盖——推进与回退的判断错了，
 *  台账就会给出错误的"可以进入下一阶段"。 */

export const STAGES = ['assess', 'configure', 'deploy', 'accept', 'handover', 'ops'] as const
export type StageKey = (typeof STAGES)[number]

export const STAGE_LABEL: Record<StageKey, string> = {
  assess: '评估',
  configure: '配置',
  deploy: '部署',
  accept: '验收',
  handover: '交付',
  ops: '运维交接',
}

export type LampTone = 'ok' | 'warn' | 'fault' | 'live' | 'off'

/** 单次部署内部的执行段（引擎口径），与六阶段台账是两套词表，不能混用。 */
export const ENGINE_STAGES = ['preflight', 'artifacts', 'data', 'app', 'edge', 'verify'] as const
export const ENGINE_STAGE_LABEL: Record<string, string> = {
  preflight: '预检',
  artifacts: '制品就绪',
  data: '数据层',
  app: '应用层',
  edge: '入口层',
  verify: '验证',
}

export function engineStageLabel(stage: string): string {
  return ENGINE_STAGE_LABEL[stage] || stage || '—'
}

export function engineStageIndex(stage: string): number {
  const index = (ENGINE_STAGES as readonly string[]).indexOf(stage)
  return index < 0 ? 0 : index
}

/** 阶段推进可接受的证据类型（与后端 FDE_EVIDENCE_KINDS 一致）。 */
export const EVIDENCE_KINDS: { value: string; label: string }[] = [
  { value: 'preflight', label: '体检结果' },
  { value: 'deploy_log', label: '部署日志摘要' },
  { value: 'acceptance', label: '验收用例结果' },
  { value: 'eval_run', label: '评测集运行结果' },
  { value: 'handover', label: '交付材料' },
  { value: 'ops_handover', label: '运维交接材料' },
  { value: 'bundle', label: '证据包' },
]

export interface FdeProject {
  id: string
  code: string
  customer_name: string
  mode: string
  stage: string
  stage_label: string
  status: string
  owner: string
  target_host: string
  host_profile: Record<string, unknown>
  current_version: string
  note: string
  created_at: string
  updated_at: string
}

export interface FdeStage {
  stage: string
  label: string
  status: string
  is_current: boolean
  evidence_id: string
  note: string
  entered_at: string
  exited_at: string
}

export interface FdeChecklist {
  key: string
  stage: string
  title: string
  required: boolean
  status: string
  evidence_ref: string
  note: string
  updated_at: string
}

export interface FdeRun {
  id: string
  kind: string
  status: string
  mode: string
  current_stage: string
  version_from: string
  version_to: string
  exit_code: number | null
  duration_ms: number | null
  snapshot_id: string
  report_path: string
  summary: string
  host_profile: Record<string, unknown>
  started_at: string
  finished_at: string
}

export interface FdeSnapshot {
  id: string
  run_id: string
  kind: string
  path: string
  manifest_sha256: string
  size_bytes: number
  status: string
  note: string
  created_at: string
  restored_at: string
}

export interface FdeEvidence {
  id: string
  run_id: string | null
  kind: string
  filename: string
  sha256: string
  size_bytes: number
  source: string
  summary: string
  created_at: string
}

export interface FdeToken {
  id: string
  name: string
  prefix: string
  scopes: string[]
  status: string
  expires_at: string
  last_used_at: string
  revoked_at: string
  revoked_reason: string
  created_at: string
}

export interface ProjectDetail {
  project: FdeProject
  stages: FdeStage[]
  checklist: FdeChecklist[]
  runs: FdeRun[]
  snapshots: FdeSnapshot[]
  evidence: FdeEvidence[]
  tokens: FdeToken[]
}

export interface ProjectListResponse {
  items: FdeProject[]
  total: number
  page: number
  page_size: number
}

export interface AcceptanceBoard {
  projects: {
    total: number
    completed: number
    by_stage: { stage: string; label: string; count: number }[]
  }
  checklist: { pending_required: number }
  runs: { failed: number; recent: FdeRun[] }
  evidence: { total: number }
}

export function stageLabel(stage: string): string {
  return (STAGE_LABEL as Record<string, string>)[stage] || stage || '—'
}

export function stageIndex(stage: string): number {
  const index = (STAGES as readonly string[]).indexOf(stage)
  return index < 0 ? 0 : index
}

/** 项目状态 → 灯位语气。 */
export function projectTone(status: string): LampTone {
  if (status === 'completed') return 'ok'
  if (status === 'blocked') return 'fault'
  if (status === 'paused') return 'warn'
  return 'live'
}

export function projectStatusLabel(status: string): string {
  const map: Record<string, string> = { active: '进行中', blocked: '受阻', paused: '暂停', completed: '已交付' }
  return map[status] || status || '—'
}

export function checklistStatusLabel(status: string): string {
  const map: Record<string, string> = { pending: '待办', done: '已完成', waived: '已豁免', failed: '不通过' }
  return map[status] || status || '—'
}

export function checklistTone(status: string): LampTone {
  if (status === 'done') return 'ok'
  if (status === 'waived') return 'warn'
  if (status === 'failed') return 'fault'
  return 'off'
}

export interface ChecklistSummary {
  total: number
  done: number
  required: number
  pendingRequired: number
}

export function checklistSummary(items: FdeChecklist[], stage: string): ChecklistSummary {
  const rows = items.filter((item) => item.stage === stage)
  const pendingRequired = rows.filter(
    (item) => item.required && item.status !== 'done' && item.status !== 'waived',
  ).length
  return {
    total: rows.length,
    done: rows.filter((item) => item.status === 'done').length,
    required: rows.filter((item) => item.required).length,
    pendingRequired,
  }
}

/**
 * 能否推进到下一阶段。返回阻塞原因（空数组表示可推进）。
 * 规则与服务端一致：必检项必须 done/waived，且必须有证据引用或证据文件。
 */
export function advanceBlockers(
  detail: Pick<ProjectDetail, 'project' | 'checklist' | 'evidence'>,
  stage: string,
): string[] {
  const blockers: string[] = []
  const summary = checklistSummary(detail.checklist, stage)
  if (summary.pendingRequired > 0) {
    blockers.push(`还有 ${summary.pendingRequired} 个必检项未完成`)
  }
  const hasEvidence =
    detail.evidence.length > 0 ||
    detail.checklist.some((item) => item.stage === stage && Boolean(item.evidence_ref))
  if (!hasEvidence) blockers.push('本阶段还没有任何证据（体检结果 / 部署日志 / 验收结果）')
  return blockers
}

export interface TimelineRow {
  stage: string
  label: string
  status: string
  isCurrent: boolean
  checklist: ChecklistSummary
  evidenceId: string
  note: string
  enteredAt: string
  exitedAt: string
}

/** 六阶段时间轴：固定按业务顺序输出，缺记录的阶段也占位。 */
export function timeline(detail: Pick<ProjectDetail, 'project' | 'stages' | 'checklist'>): TimelineRow[] {
  const byStage = new Map(detail.stages.map((row) => [row.stage, row]))
  return STAGES.map((stage) => {
    const record = byStage.get(stage)
    return {
      stage,
      label: stageLabel(stage),
      status: record?.status || 'pending',
      isCurrent: record ? record.is_current : detail.project.stage === stage,
      checklist: checklistSummary(detail.checklist, stage),
      evidenceId: record?.evidence_id || '',
      note: record?.note || '',
      enteredAt: record?.entered_at || '',
      exitedAt: record?.exited_at || '',
    }
  })
}

export function formatDuration(ms: number | null | undefined): string {
  const value = Number(ms ?? 0)
  if (!Number.isFinite(value) || value <= 0) return '—'
  if (value < 1000) return `${Math.round(value)}ms`
  const seconds = value / 1000
  if (seconds < 60) return `${seconds.toFixed(1)}s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes}m${Math.round(seconds % 60)}s`
}

export function runKindLabel(kind: string): string {
  const map: Record<string, string> = { install: '安装', upgrade: '升级', patch: '补丁', rollback: '回滚' }
  return map[kind] || kind || '—'
}

export function runStatusTone(status: string): LampTone {
  if (status === 'succeeded') return 'ok'
  if (status === 'failed') return 'fault'
  if (status === 'running') return 'live'
  return 'off'
}

export interface RunView {
  currentStage: string
  currentStageLabel: string
  elapsed: string
  blocker: string
  done: number
  total: number
}

/** 部署运行视图：当前阶段、耗时、卡点都从一条运行记录里推出来。 */
export function runView(run: FdeRun): RunView {
  const stage = run.current_stage || (run.status === 'succeeded' ? 'verify' : '')
  return {
    currentStage: stage,
    currentStageLabel: stage ? engineStageLabel(stage) : '—',
    elapsed: formatDuration(run.duration_ms),
    blocker: run.status === 'failed' ? run.summary || '运行失败，详见日志' : '',
    done: run.status === 'succeeded' ? ENGINE_STAGES.length : engineStageIndex(stage),
    total: ENGINE_STAGES.length,
  }
}

/** 新建项目后给实施同学的第一条命令。 */
export function firstCommand(code: string): string {
  return `python3 tools/fde/fde.py init --dir ./${code.toLowerCase()} --code ${code}`
}

export function acceptanceTiles(
  board: AcceptanceBoard,
): { label: string; value: number; tone: 'neutral' | 'accent' | 'warn' | 'danger' }[] {
  return [
    { label: '实施项目', value: board.projects.total, tone: 'neutral' },
    { label: '已交付', value: board.projects.completed, tone: 'accent' },
    { label: '待推进必检项', value: board.checklist.pending_required, tone: 'warn' },
    { label: '失败运行', value: board.runs.failed, tone: 'danger' },
  ]
}
