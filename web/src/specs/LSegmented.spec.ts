import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LSegmented from '@design/ui/LSegmented.vue'

const options = [
  { label: '全部', value: 'all' },
  { label: '进行中', value: 'running' },
]

describe('LSegmented', () => {
  it('tabs 模式语义为 tablist/tab，并标出选中项', () => {
    const wrapper = mount(LSegmented, { props: { modelValue: 'all', options } })
    expect(wrapper.attributes('role')).toBe('tablist')
    const items = wrapper.findAll('.lseg__item')
    expect(items[0].attributes('role')).toBe('tab')
    expect(items[0].attributes('aria-selected')).toBe('true')
    expect(items[1].attributes('aria-selected')).toBe('false')
  })

  it('filter 模式改用 group + aria-pressed，避免被读成标签页', () => {
    const wrapper = mount(LSegmented, { props: { modelValue: 'running', options, mode: 'filter', label: '任务筛选' } })
    expect(wrapper.attributes('role')).toBe('group')
    expect(wrapper.attributes('aria-label')).toBe('任务筛选')
    const items = wrapper.findAll('.lseg__item')
    expect(items[0].attributes('role')).toBeUndefined()
    expect(items[1].attributes('aria-pressed')).toBe('true')
  })

  it('点击抛出所选项', async () => {
    const wrapper = mount(LSegmented, { props: { modelValue: 'all', options } })
    await wrapper.findAll('.lseg__item')[1].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['running'])
  })
})
