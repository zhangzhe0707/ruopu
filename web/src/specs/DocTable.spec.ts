import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DocTable, { type DocTableRow } from '@/components/DocTable.vue'

const base: DocTableRow = {
  ordinal: 1,
  sheet: '',
  page: 3,
  rows: 2,
  cols: 3,
  cells: [
    ['指标', '阈值', '责任'],
    ['预付款', '30%', '财务'],
  ],
  merged: [],
  heuristic: false,
}

describe('DocTable', () => {
  it('渲染单元格网格与尺寸说明', () => {
    const wrapper = mount(DocTable, { props: { table: base } })
    expect(wrapper.findAll('td')).toHaveLength(6)
    expect(wrapper.text()).toContain('2 行 × 3 列')
    expect(wrapper.text()).toContain('第 3 页')
    expect(wrapper.find('.doctable__flag').exists()).toBe(false)
  })

  it('合并区间转成 rowspan/colspan，被覆盖的格子不再输出', () => {
    const wrapper = mount(DocTable, {
      props: { table: { ...base, merged: [[0, 0, 2, 1]] } },
    })
    const cells = wrapper.findAll('td')
    expect(cells).toHaveLength(5)
    const first = cells[0].element as HTMLTableCellElement
    expect(first.getAttribute('rowspan')).toBe('2')
  })

  it('启发式表格明确标注，避免被当成原始结构', () => {
    const wrapper = mount(DocTable, { props: { table: { ...base, heuristic: true } } })
    expect(wrapper.find('.doctable__flag').text()).toBe('启发式还原')
  })
})
