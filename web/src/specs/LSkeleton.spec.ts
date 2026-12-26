import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LSkeleton from '@design/ui/LSkeleton.vue'

describe('LSkeleton', () => {
  it('默认三行骨架，容器标记为忙碌', () => {
    const wrapper = mount(LSkeleton)
    expect(wrapper.attributes('aria-busy')).toBe('true')
    expect(wrapper.findAll('.lskel__bar')).toHaveLength(3)
  })

  it('rows 与 height 可配，末行宽度收窄以模拟正文', () => {
    const wrapper = mount(LSkeleton, { props: { rows: 2, height: 16 } })
    const bars = wrapper.findAll('.lskel__bar')
    expect(bars).toHaveLength(2)
    expect(bars[0].attributes('style')).toContain('height: 16px')
    expect(bars[1].attributes('style')).toContain('width: 62%')
    expect(bars[0].attributes('style')).toContain('width: 100%')
  })
})
