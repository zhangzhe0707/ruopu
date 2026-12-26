import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LStat from '@design/ui/LStat.vue'

describe('LStat', () => {
  it('渲染标签、数值与单位，默认中性语气', () => {
    const wrapper = mount(LStat, { props: { label: '本月费用', value: 128, unit: 'CNY' } })
    expect(wrapper.find('.lstat__label').text()).toBe('本月费用')
    expect(wrapper.find('.lstat__num').text()).toBe('128')
    expect(wrapper.find('.lstat__unit').text()).toBe('CNY')
    expect(wrapper.classes()).toContain('lstat--neutral')
  })

  it('没有单位与提示时不渲染空节点，语气可切换', () => {
    const wrapper = mount(LStat, { props: { label: '待确认', value: 0, tone: 'warn' } })
    expect(wrapper.find('.lstat__unit').exists()).toBe(false)
    expect(wrapper.find('.lstat__hint').exists()).toBe(false)
    expect(wrapper.classes()).toContain('lstat--warn')
  })
})
