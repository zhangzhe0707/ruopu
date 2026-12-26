import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LPlateName from '@design/ui/LPlateName.vue'

describe('LPlateName', () => {
  it('渲染租户名与隔离形态', () => {
    const wrapper = mount(LPlateName, { props: { name: 'ACME', form: '独立库' } })
    expect(wrapper.find('.plate__name').text()).toBe('ACME')
    expect(wrapper.find('.plate__form').text()).toBe('独立库')
  })

  it('没有隔离形态时不渲染该节点，dense 只加修饰类', () => {
    const wrapper = mount(LPlateName, { props: { name: 'ACME', dense: true } })
    expect(wrapper.find('.plate__form').exists()).toBe(false)
    expect(wrapper.classes()).toContain('is-dense')
  })
})
