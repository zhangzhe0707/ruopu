import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LCommandItem from '@design/ui/LCommandItem.vue'

describe('LCommandItem', () => {
  it('渲染标签、提示、分组与快捷键，默认未选中', () => {
    const wrapper = mount(LCommandItem, {
      props: { label: '知识库', hint: '文档与检索', group: '导航', shortcut: 'g k' },
    })
    expect(wrapper.attributes('role')).toBe('option')
    expect(wrapper.attributes('aria-selected')).toBe('false')
    expect(wrapper.text()).toContain('文档与检索')
    expect(wrapper.find('.lcmd-item__group').text()).toBe('导航')
    expect(wrapper.find('kbd').text()).toBe('g k')
  })

  it('active 时高亮并派发 select', async () => {
    const wrapper = mount(LCommandItem, { props: { label: '新建任务', active: true } })
    expect(wrapper.classes()).toContain('is-active')
    expect(wrapper.attributes('aria-selected')).toBe('true')
    await wrapper.trigger('click')
    expect(wrapper.emitted('select')).toBeTruthy()
  })
})
