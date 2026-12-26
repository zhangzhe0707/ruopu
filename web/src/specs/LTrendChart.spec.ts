import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTrendChart from '@design/ui/LTrendChart.vue'

describe('LTrendChart', () => {
  it('无障碍摘要包含峰值与合计', () => {
    const wrapper = mount(LTrendChart, {
      props: {
        points: [
          { x: '00:00', y: 2 },
          { x: '00:15', y: 5 },
        ],
        label: '近 24 小时运行',
        unit: ' 次',
      },
    })
    const label = wrapper.get('svg').attributes('aria-label') || ''
    expect(label).toContain('近 24 小时运行')
    expect(label).toContain('最高 5')
    expect(label).toContain('合计 7')
  })

  it('超过 96 点按等距抽样，避免路径过长', () => {
    const points = Array.from({ length: 200 }, (_, index) => ({ x: String(index), y: index }))
    const wrapper = mount(LTrendChart, { props: { points, label: '点数' } })
    expect(wrapper.findAll('circle').length).toBeLessThanOrEqual(96)
  })

  it('空数据不抛错，摘要说明暂无数据', () => {
    const wrapper = mount(LTrendChart, { props: { points: [], label: '空' } })
    expect(wrapper.get('svg').attributes('aria-label')).toContain('暂无数据')
    expect(wrapper.get('path').attributes('d')).toBe('')
  })
})
