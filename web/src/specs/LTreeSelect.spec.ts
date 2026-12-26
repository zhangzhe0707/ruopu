import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTreeSelect from '@design/ui/LTreeSelect.vue'

const nodes = [{ id: 'a', label: '一部', children: [{ id: 'a-1', label: '前端' }] }]

describe('LTreeSelect', () => {
  it('已选值按节点树回填标签，深层节点也能找到', () => {
    const wrapper = mount(LTreeSelect, {
      props: { nodes, modelValue: 'a-1', label: '部门' },
      attachTo: document.body,
    })
    expect(wrapper.get('.ltreesel__value').text()).toBe('前端')
    expect(wrapper.get('button').attributes('aria-haspopup')).toBe('tree')
    wrapper.unmount()
  })

  it('未选值时显示占位并标为空态', () => {
    const wrapper = mount(LTreeSelect, { props: { nodes, label: '部门', placeholder: '选部门' } })
    expect(wrapper.get('.ltreesel__value').text()).toBe('选部门')
    // 根节点是 PopoverRoot（不渲染 DOM），空态类在触发器按钮上
    expect(wrapper.get('button').classes()).toContain('is-empty')
    wrapper.unmount()
  })
})
