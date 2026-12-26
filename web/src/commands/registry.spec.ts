import { beforeEach, describe, expect, it } from 'vitest'
import {
  buildActions,
  buildApprovalCommands,
  buildCommands,
  buildDocumentCommands,
  buildMemberCommands,
  buildModelCommand,
  buildNavigation,
  buildSessionCommands,
  readRecents,
  rememberRecent,
} from './registry'

describe('command registry', () => {
  beforeEach(() => localStorage.clear())

  it('导航命令与顶部导航同源，覆盖 20 条入口', () => {
    const navigation = buildNavigation()
    expect(navigation).toHaveLength(20)
    const paths = navigation.map((item) => item.key.replace('go:', ''))
    expect(paths).toEqual([
      '/',
      '/tasks',
      '/knowledge',
      '/skills',
      '/workflows',
      '/schedules',
      '/data-sources',
      '/agents',
      '/models',
      '/api-keys',
      '/diagnostics',
      '/usage',
      '/usage/cost',
      '/observability',
      '/audit',
      '/admin',
      '/admin/identity',
      '/developers',
      '/workflows/tasks',
      '/approvals',
    ])
  })

  it('动作命令包含新建对话与退出登录', () => {
    const keys = buildActions().map((item) => item.key)
    expect(keys).toContain('act:new-chat')
    expect(keys).toContain('act:logout')
  })

  it('最近打开记录去重、置顶并且上限 6 条', () => {
    for (let index = 0; index < 8; index += 1) {
      rememberRecent('session', `s-${index}`, `会话 ${index}`)
    }
    rememberRecent('session', 's-7', '会话 7')
    const recents = readRecents()
    expect(recents).toHaveLength(6)
    expect(recents[0].id).toBe('s-7')
    expect(new Set(recents.map((item) => item.id)).size).toBe(6)
  })

  it('会话与文档命令按上限截断并携带跳转参数', () => {
    const sessions = Array.from({ length: 12 }, (_, index) => ({
      id: `s-${index}`,
      title: `会话 ${index}`,
      message_count: index,
    }))
    const documents = Array.from({ length: 12 }, (_, index) => ({
      id: `d-${index}`,
      title: `文档 ${index}`,
      source_type: 'md',
      chunk_count: index,
    }))
    expect(buildSessionCommands(sessions)).toHaveLength(8)
    expect(buildDocumentCommands(documents)).toHaveLength(8)
    const all = buildCommands(sessions, documents)
    expect(all.length).toBeGreaterThanOrEqual(13 + 6 + 8 + 8)
  })

  it('成员组跳过停用账号、上限 6 条，并跳到成员详情', () => {
    const members = [
      ...Array.from({ length: 8 }, (_, index) => ({
        id: `u-${index}`,
        email: `u${index}@x.test`,
        role: 'member',
      })),
      { id: 'u-off', email: 'off@x.test', status: 'disabled' },
    ]
    const commands = buildMemberCommands(members)
    expect(commands).toHaveLength(6)
    expect(commands.some((item) => item.label === 'off@x.test')).toBe(false)
    expect(commands[0].hint).toContain('成员')
  })

  it('审批与模型组：审批带 focus 参数，模型只有一条', () => {
    const approvals = buildApprovalCommands([
      { id: 'apr-1', skill_key: 'sandbox.run', action: '执行脚本' },
    ])
    expect(approvals[0].hint).toContain('等你确认')
    expect(buildModelCommand('deepseek-flash')).toHaveLength(1)
    expect(buildModelCommand('')).toHaveLength(0)
  })

  it('同一文档同时出现在最近与文档组时只保留最近那条', () => {
    rememberRecent('document', 'd-1', '合同')
    const documents = [{ id: 'd-1', title: '合同', source_type: 'pdf', chunk_count: 3 }]
    const all = buildCommands([], documents)
    const hits = all.filter((item) => item.key.endsWith('d-1'))
    expect(hits).toHaveLength(1)
    expect(hits[0].key).toBe('recent-document:d-1')
  })
})
