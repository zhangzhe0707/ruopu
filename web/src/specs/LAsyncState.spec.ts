import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import LAsyncState from '@design/ui/LAsyncState.vue'

describe('LAsyncState', () => {
  it('加载态渲染骨架而不是内容，行数可配', () => {
    const wrapper = mount(LAsyncState, {
      props: { loading: true, rows: 4 },
      slots: { default: '<p class="real">内容</p>' },
    })
    expect(wrapper.findAll('.lskel__bar')).toHaveLength(4)
    expect(wrapper.find('.real').exists()).toBe(false)
  })

  it('失败态给出原因、重试与复制诊断', async () => {
    const wrapper = mount(LAsyncState, { props: { error: '无法连接后端服务' } })
    expect(wrapper.attributes('role') ?? '').not.toBe('alert')
    expect(wrapper.find('.lasync__panel--error').attributes('role')).toBe('alert')
    expect(wrapper.text()).toContain('加载失败')
    expect(wrapper.text()).toContain('无法连接后端服务')
    const buttons = wrapper.findAll('button').map((b) => b.text())
    expect(buttons).toContain('重试')
    expect(buttons).toContain('复制诊断')
    await wrapper.findAll('button')[0].trigger('click')
    expect(wrapper.emitted('retry')).toBeTruthy()
  })

  it('未知态明确不给重试，只给刷新查看', async () => {
    const wrapper = mount(LAsyncState, { props: { error: '请求超时，结果未知', unknown: true } })
    expect(wrapper.text()).toContain('结果未知')
    const buttons = wrapper.findAll('button').map((b) => b.text())
    expect(buttons).toEqual(['刷新查看'])
    await wrapper.find('button').trigger('click')
    expect(wrapper.emitted('refresh')).toBeTruthy()
  })

  it('空态渲染标题、提示与下一步动作插槽', () => {
    const wrapper = mount(LAsyncState, {
      props: { empty: true, emptyTitle: '还没有任务', emptyHint: '新建一个任务开始' },
      slots: { 'empty-action': '<button class="next">新建任务</button>' },
    })
    expect(wrapper.find('.lempty__title').text()).toBe('还没有任务')
    expect(wrapper.find('.lempty__hint').text()).toBe('新建一个任务开始')
    expect(wrapper.find('.next').exists()).toBe(true)
  })

  it('多态并存时按 未知 > 失败 > 加载 > 空 取优先级', () => {
    const unknown = mount(LAsyncState, { props: { unknown: true, error: 'x', loading: true, empty: true } })
    expect(unknown.find('.lasync__panel--unknown').exists()).toBe(true)
    expect(unknown.find('.lskel').exists()).toBe(false)

    const failed = mount(LAsyncState, { props: { error: 'x', loading: true, empty: true } })
    expect(failed.find('.lasync__panel--error').exists()).toBe(true)

    const loading = mount(LAsyncState, { props: { loading: true, empty: true } })
    expect(loading.find('.lskel').exists()).toBe(true)

    const empty = mount(LAsyncState, { props: { empty: true } })
    expect(empty.find('.lempty').exists()).toBe(true)
  })

  it('有内容时透传默认插槽', () => {
    const wrapper = mount(LAsyncState, { slots: { default: '<p class="real">内容</p>' } })
    expect(wrapper.find('.real').exists()).toBe(true)
  })
})
