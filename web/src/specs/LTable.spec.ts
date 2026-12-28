import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTable from '@design/ui/LTable.vue'

const columns = [
  { key: 'name', title: '名称' },
  { key: 'count', title: '数量', mono: true },
]

describe('LTable', () => {
  it('渲染表头与数据行', () => {
    const wrapper = mount(LTable, {
      props: { columns, rows: [{ id: 'a', name: '甲', count: 3 }] },
    })
    expect(wrapper.findAll('thead th')).toHaveLength(2)
    expect(wrapper.text()).toContain('甲')
    expect(wrapper.text()).toContain('3')
  })

  it('空数据展示占位文案', () => {
    const wrapper = mount(LTable, { props: { columns, rows: [], empty: '暂无记录' } })
    expect(wrapper.find('.ltable__state').text()).toBe('暂无记录')
  })

  it('提供按列的具名插槽以自定义单元格', () => {
    const wrapper = mount(LTable, {
      props: { columns, rows: [{ id: 'a', name: '乙', count: 1 }] },
      slots: { 'cell-name': '<strong class="custom">自定义</strong>' },
    })
    expect(wrapper.find('.custom').exists()).toBe(true)
  })

  it('每个单元格带列名与统一包裹层，窄屏可折叠成卡片', () => {
    const wrapper = mount(LTable, {
      props: { columns, rows: [{ id: 'a', name: '丙', count: 2 }] },
    })
    const cells = wrapper.findAll('tbody td')
    expect(cells.map((cell) => cell.attributes('data-label'))).toEqual(['名称', '数量'])
    expect(wrapper.findAll('.ltable__cell')).toHaveLength(2)
  })
})
