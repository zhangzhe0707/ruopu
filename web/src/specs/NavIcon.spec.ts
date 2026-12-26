import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import NavIcon from '@design/ui/NavIcon.vue'

describe('NavIcon', () => {
  it('按名称取路径，并默认 18px、对读屏隐藏', () => {
    const wrapper = mount(NavIcon, { props: { name: 'chat' } })
    expect(wrapper.findAll('path')).toHaveLength(3)
    expect(wrapper.attributes('width')).toBe('18')
    expect(wrapper.attributes('aria-hidden')).toBe('true')
  })

  it('未知名称回落到 dashboard，size 可改', () => {
    const wrapper = mount(NavIcon, { props: { name: 'not-a-real-icon', size: 24 } })
    expect(wrapper.findAll('path')).toHaveLength(4)
    expect(wrapper.attributes('width')).toBe('24')
    expect(wrapper.attributes('height')).toBe('24')
  })
})
