import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LSpinner from '@design/ui/LSpinner.vue'

describe('LSpinner', () => {
  it('无可视文案时仍带默认可访问名与 role=status', () => {
    const wrapper = mount(LSpinner)
    expect(wrapper.attributes('role')).toBe('status')
    expect(wrapper.attributes('aria-label')).toBe('加载中')
    expect(wrapper.find('.lspin__label').exists()).toBe(false)
  })

  it('给出 label 时渲染文字，并按 size 设置直径', () => {
    const wrapper = mount(LSpinner, { props: { label: '正在跑', size: 20 } })
    expect(wrapper.text()).toBe('正在跑')
    const ring = wrapper.find('.lspin__ring')
    expect(ring.attributes('style')).toContain('width: 20px')
    expect(ring.attributes('aria-hidden')).toBe('true')
  })
})
