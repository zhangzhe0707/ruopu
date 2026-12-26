import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTree from '@design/ui/LTree.vue'

const nodes = [
  {
    id: 'rd',
    label: '研发',
    children: [
      { id: 'rd-a', label: '平台组' },
      { id: 'rd-b', label: '数据组', disabled: true },
    ],
  },
  { id: 'ops', label: '运维' },
]

describe('LTree', () => {
  it('收起时不渲染子节点，展开后按层级输出', async () => {
    const wrapper = mount(LTree, { props: { nodes, label: '部门', expanded: [] } })
    expect(wrapper.findAll('[role="treeitem"]')).toHaveLength(2)
    await wrapper.findAll('[role="treeitem"]')[0].trigger('click')
    expect(wrapper.emitted('toggle')?.[0]).toEqual(['rd', true])
    await wrapper.setProps({ expanded: ['rd'] })
    const rows = wrapper.findAll('[role="treeitem"]')
    expect(rows).toHaveLength(4)
    expect(rows[1].attributes('aria-level')).toBe('2')
  })

  it('禁用的子节点不被选中', async () => {
    const wrapper = mount(LTree, { props: { nodes, label: '部门', expanded: ['rd'] } })
    const rows = wrapper.findAll('[role="treeitem"]')
    await rows[2].trigger('click')
    expect(wrapper.emitted('update:selected')).toBeUndefined()
    await rows[1].trigger('click')
    expect(wrapper.emitted('update:selected')?.[0]).toEqual(['rd-a'])
  })

  it('方向键移动活动项，Enter 选中', async () => {
    const wrapper = mount(LTree, { props: { nodes, label: '部门', expanded: ['rd'] }, attachTo: document.body })
    const tree = wrapper.get('[role="tree"]')
    await tree.trigger('keydown', { key: 'ArrowDown' })
    await tree.trigger('keydown', { key: 'ArrowDown' })
    await tree.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:selected')?.[0]).toEqual(['rd-a'])
    await tree.trigger('keydown', { key: 'End' })
    await tree.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:selected')?.[1]).toEqual(['ops'])
    wrapper.unmount()
  })
})
