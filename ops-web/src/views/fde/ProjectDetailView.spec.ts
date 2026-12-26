import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ProjectDetail } from '@/lib/fde'

const detailPayload: ProjectDetail = {
  project: {
    id: 'p1',
    code: 'ACME-01',
    customer_name: 'Acme 制造',
    mode: 'private',
    stage: 'deploy',
    stage_label: '部署',
    status: 'active',
    owner: 'FDE 张',
    target_host: '10.0.0.11',
    host_profile: {},
    current_version: '182e5eb',
    note: '',
    created_at: '2026-11-27T10:00:00Z',
    updated_at: '2026-11-27T10:40:00Z',
  },
  stages: [
    { stage: 'assess', label: '评估', status: 'done', is_current: false, evidence_id: 'ev-1', note: '', entered_at: '2026-11-27T09:00:00Z', exited_at: '2026-11-27T10:00:00Z' },
    { stage: 'configure', label: '配置', status: 'done', is_current: false, evidence_id: 'ev-2', note: '', entered_at: '2026-11-27T10:00:00Z', exited_at: '2026-11-27T10:10:00Z' },
    { stage: 'deploy', label: '部署', status: 'pending', is_current: true, evidence_id: '', note: '', entered_at: '2026-11-27T10:10:00Z', exited_at: '' },
  ],
  checklist: [
    { key: 'deploy_smoke', stage: 'deploy', title: '端到端冒烟通过', required: true, status: 'pending', evidence_ref: '', note: '', updated_at: '' },
  ],
  runs: [
    {
      id: 'run-1',
      kind: 'install',
      status: 'succeeded',
      mode: 'private',
      current_stage: 'verify',
      version_from: '',
      version_to: '182e5eb',
      exit_code: 0,
      duration_ms: 868_698,
      snapshot_id: '',
      report_path: 'fde/state/runs/20261127T104253-3793/report.md',
      summary: '六段全过',
      host_profile: {},
      started_at: '2026-11-27T10:42:53Z',
      finished_at: '2026-11-27T10:58:51Z',
    },
  ],
  snapshots: [],
  evidence: [],
  tokens: [],
}

vi.mock('@/api/fde', () => ({
  getProject: vi.fn(async () => detailPayload),
  advanceStage: vi.fn(),
  rollbackStage: vi.fn(),
  setChecklist: vi.fn(),
  issueToken: vi.fn(),
  revokeToken: vi.fn(),
}))

describe('实施项目详情页', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('渲染六阶段时间轴与真实运行的部署视图', async () => {
    const View = (await import('./ProjectDetailView.vue')).default
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/fde/projects', name: 'fde-projects', component: { template: '<div />' } },
        { path: '/fde/projects/:id', name: 'fde-project', component: View },
      ],
    })
    await router.push('/fde/projects/p1')
    await router.isReady()

    const wrapper = mount(View, { global: { plugins: [router] } })
    await flushPromises()

    const text = wrapper.text()
    // 台账身份与状态
    expect(text).toContain('ACME-01')
    expect(text).toContain('Acme 制造')
    // 六阶段时间轴（缺记录的阶段也占位）
    expect(text).toContain('六阶段时间轴')
    for (const label of ['评估', '配置', '部署', '验收', '交付', '运维交接']) {
      expect(text).toContain(label)
    }
    // 部署运行视图：跑的是引擎阶段的词表，不是台账六阶段
    expect(text).toContain('验证')
    // 868.698s → 14m29s（秒部分四舍五入）
    expect(text).toContain('14m29s')
    // 出口条件：必检未完成 → 推进按钮禁用
    expect(text).toContain('还有 1 个必检项未完成')
    const advance = wrapper.findAll('button').find((btn) => btn.text().includes('推进阶段'))
    expect(advance?.attributes('disabled')).toBeDefined()
  })
})
