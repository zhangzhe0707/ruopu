import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LEtchLabel from '@design/ui/LEtchLabel.vue'

describe('LEtchLabel', () => {
  it('默认渲染为 span，并带静默语气类', () => {
    const wrapper = mount(LEtchLabel, { props: { text: 'STATUS' } })
    expect(wrapper.element.tagName).toBe('SPAN')
    expect(wrapper.classes()).toContain('etch--muted')
    expect(wrapper.text()).toBe('STATUS')
  })

  it('tone 与 as 可改，信号语气单独成类', () => {
    const wrapper = mount(LEtchLabel, { props: { text: '待签', tone: 'signal', as: 'div' } })
    expect(wrapper.element.tagName).toBe('DIV')
    expect(wrapper.classes()).toContain('etch--signal')
    expect(wrapper.classes()).not.toContain('etch--muted')
  })
})
