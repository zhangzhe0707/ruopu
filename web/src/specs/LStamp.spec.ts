import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LStamp from '@design/ui/LStamp.vue'

describe('LStamp', () => {
  it('默认是信号语气、文案为待签', () => {
    const wrapper = mount(LStamp)
    expect(wrapper.text()).toBe('待签')
    expect(wrapper.classes()).toContain('stamp--signal')
  })

  it('完成与故障语气替换信号类，不叠加', () => {
    const ok = mount(LStamp, { props: { tone: 'ok', text: '已签' } })
    expect(ok.classes()).toContain('stamp--ok')
    expect(ok.classes()).not.toContain('stamp--signal')
    const fault = mount(LStamp, { props: { tone: 'fault' } })
    expect(fault.classes()).toContain('stamp--fault')
  })
})
