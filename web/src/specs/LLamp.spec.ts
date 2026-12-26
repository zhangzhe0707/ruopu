import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LLamp from '@design/ui/LLamp.vue'

describe('LLamp', () => {
  it('默认熄灭，状态映射为独立类名', () => {
    expect(mount(LLamp).classes()).toContain('lamp--off')
    expect(mount(LLamp, { props: { state: 'fault' } }).classes()).toContain('lamp--fault')
  })

  it('大号与呼吸态分别加类，且不承担文字语义', () => {
    const wrapper = mount(LLamp, { props: { state: 'live', size: 'lg', pulse: true } })
    expect(wrapper.classes()).toEqual(expect.arrayContaining(['lamp--lg', 'is-pulse', 'lamp--live']))
    expect(wrapper.attributes('aria-hidden')).toBe('true')
    expect(wrapper.text()).toBe('')
  })
})
