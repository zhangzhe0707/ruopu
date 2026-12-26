import { describe, expect, it } from 'vitest'
import {
  STAGES,
  advanceBlockers,
  acceptanceTiles,
  checklistSummary,
  firstCommand,
  formatDuration,
  projectStatusLabel,
  runView,
  stageIndex,
  stageLabel,
  timeline,
  type AcceptanceBoard,
  type FdeChecklist,
  type FdeProject,
  type FdeRun,
  type FdeStage,
} from './fde'

function project(stage: string): FdeProject {
  return {
    id: 'p1',
    code: 'ACME-01',
    customer_name: 'Acme',
    mode: 'private',
    stage,
    stage_label: stageLabel(stage),
    status: 'active',
    owner: '',
    target_host: '',
    host_profile: {},
    current_version: '',
    note: '',
    created_at: '2026-11-27T00:00:00Z',
    updated_at: '2026-11-27T00:00:00Z',
  }
}

function item(stage: string, key: string, status: string, required = true, evidence = ''): FdeChecklist {
  return { key, stage, title: key, required, status, evidence_ref: evidence, note: '', updated_at: '' }
}

function stageRow(stage: string, status: string, current = false, evidence = ''): FdeStage {
  return {
    stage,
    label: stageLabel(stage),
    status,
    is_current: current,
    evidence_id: evidence,
    note: '',
    entered_at: '2026-11-27T00:00:00Z',
    exited_at: '',
  }
}

function run(over: Partial<FdeRun> = {}): FdeRun {
  return {
    id: 'r1',
    kind: 'install',
    status: 'running',
    mode: 'private',
    current_stage: 'app',
    version_from: '',
    version_to: '',
    exit_code: null,
    duration_ms: 12_000,
    snapshot_id: '',
    report_path: '',
    summary: '',
    host_profile: {},
    started_at: '2026-11-27T00:00:00Z',
    finished_at: '',
    ...over,
  }
}

describe('fde 阶段口径', () => {
  it('六阶段按业务顺序固定', () => {
    expect(STAGES).toEqual(['assess', 'configure', 'deploy', 'accept', 'handover', 'ops'])
    expect(stageIndex('deploy')).toBe(2)
    expect(stageIndex('unknown')).toBe(0)
    expect(stageLabel('handover')).toBe('交付')
  })

  it('项目状态映射为中文', () => {
    expect(projectStatusLabel('completed')).toBe('已交付')
    expect(projectStatusLabel('blocked')).toBe('受阻')
  })
})

describe('检查项与出口条件', () => {
  it('按阶段汇总必检待办', () => {
    const items = [
      item('assess', 'a1', 'done'),
      item('assess', 'a2', 'pending'),
      item('assess', 'a3', 'waived', false),
      item('deploy', 'd1', 'pending'),
    ]
    const summary = checklistSummary(items, 'assess')
    expect(summary.total).toBe(3)
    expect(summary.done).toBe(1)
    expect(summary.required).toBe(2)
    expect(summary.pendingRequired).toBe(1)
  })

  it('必检未完成时不能推进', () => {
    const detail = {
      project: project('assess'),
      checklist: [item('assess', 'a1', 'pending')],
      evidence: [],
    }
    const blockers = advanceBlockers(detail, 'assess')
    expect(blockers.some((text) => text.includes('必检项未完成'))).toBe(true)
  })

  it('没有证据时不能推进', () => {
    const detail = {
      project: project('assess'),
      checklist: [item('assess', 'a1', 'done')],
      evidence: [],
    }
    expect(advanceBlockers(detail, 'assess')).toContain('本阶段还没有任何证据（体检结果 / 部署日志 / 验收结果）')
  })

  it('必检完成且有证据后可推进', () => {
    const detail = {
      project: project('assess'),
      checklist: [item('assess', 'a1', 'done', true, 'runs/20261127')],
      evidence: [],
    }
    expect(advanceBlockers(detail, 'assess')).toEqual([])
  })
})

describe('时间轴与运行视图', () => {
  it('缺记录的阶段也占位，且标记当前段', () => {
    const detail = {
      project: project('deploy'),
      stages: [stageRow('assess', 'done'), stageRow('configure', 'done'), stageRow('deploy', 'pending', true)],
      checklist: [item('deploy', 'd1', 'pending')],
    }
    const rows = timeline(detail)
    expect(rows).toHaveLength(6)
    expect(rows.map((row) => row.stage)).toEqual([...STAGES])
    expect(rows[2].isCurrent).toBe(true)
    expect(rows[3].status).toBe('pending')
    expect(rows[2].checklist.pendingRequired).toBe(1)
  })

  it('失败运行给出卡点，成功运行记满进度', () => {
    expect(runView(run()).currentStageLabel).toBe('应用层')
    const failed = runView(run({ status: 'failed', summary: 'edge 未就绪' }))
    expect(failed.blocker).toBe('edge 未就绪')
    const ok = runView(run({ status: 'succeeded', current_stage: 'verify' }))
    expect(ok.done).toBe(STAGES.length)
  })

  it('耗时格式化', () => {
    expect(formatDuration(0)).toBe('—')
    expect(formatDuration(850)).toBe('850ms')
    expect(formatDuration(12_400)).toBe('12.4s')
    expect(formatDuration(125_000)).toBe('2m5s')
  })
})

describe('看板与命令', () => {
  it('看板卡片取数', () => {
    const board: AcceptanceBoard = {
      projects: { total: 3, completed: 1, by_stage: [] },
      checklist: { pending_required: 4 },
      runs: { failed: 2, recent: [] },
      evidence: { total: 9 },
    }
    const tiles = acceptanceTiles(board)
    expect(tiles.map((tile) => tile.value)).toEqual([3, 1, 4, 2])
  })

  it('首条命令带项目编号', () => {
    expect(firstCommand('ACME-01')).toContain('--code ACME-01')
    expect(firstCommand('ACME-01')).toContain('./acme-01')
  })
})
