import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LProgress from '@design/ui/LProgress.vue'

describe('LProgress', () => {
  it('按 value/max 折算宽度', () => {
    const wrapper = mount(LProgress, { props: { value: 30, max: 120 } })
    expect(wrapper.find('.lprog__fill').attributes('style')).toContain('width: 25%')
  })

  it('超出上限截断到 100%，max 为 0 时归零', () => {
    const over = mount(LProgress, { props: { value: 150 } })
    expect(over.find('.lprog__fill').attributes('style')).toContain('width: 100%')
    const zero = mount(LProgress, { props: { value: 40, max: 0 } })
    expect(zero.find('.lprog__fill').attributes('style')).toContain('width: 0%')
  })

  it('showValue 时输出整数百分比与语气类', () => {
    const wrapper = mount(LProgress, { props: { value: 2, max: 3, showValue: true, tone: 'warn' } })
    expect(wrapper.find('.lprog__value').text()).toBe('67%')
    expect(wrapper.find('.lprog__fill').classes()).toContain('lprog__fill--warn')
  })
})
