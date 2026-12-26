import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTag from '@design/ui/LTag.vue'

describe('LTag', () => {
  it('按语气输出对应类名', () => {
    const wrapper = mount(LTag, { props: { tone: 'warn' }, slots: { default: '桩通道' } })
    expect(wrapper.classes()).toContain('ltag--warn')
    expect(wrapper.text()).toBe('桩通道')
  })

  it('等宽与紧凑修饰类可叠加', () => {
    const wrapper = mount(LTag, { props: { mono: true, dense: true }, slots: { default: '×' } })
    expect(wrapper.classes()).toContain('is-mono')
    expect(wrapper.classes()).toContain('is-dense')
  })
})
