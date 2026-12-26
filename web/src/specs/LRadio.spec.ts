import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LRadio from '@design/ui/LRadio.vue'

const options = [
  { label: '串行', value: 'sequential' },
  { label: '并行', value: 'parallel', hint: '2 路' },
]

describe('LRadio', () => {
  it('渲染全部选项与提示，方向类可切换', () => {
    const wrapper = mount(LRadio, { props: { modelValue: 'sequential', options, direction: 'column' } })
    expect(wrapper.findAll('.lradio__item')).toHaveLength(2)
    expect(wrapper.find('.lradio__hint').text()).toBe('2 路')
    expect(wrapper.classes()).toContain('lradio--column')
  })

  it('点击未选项抛出该值，禁用时不抛出', async () => {
    const wrapper = mount(LRadio, { props: { modelValue: 'sequential', options }, attachTo: document.body })
    await wrapper.findAll('.lradio__dot')[1].trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['parallel'])
    wrapper.unmount()

    const disabled = mount(LRadio, { props: { modelValue: 'sequential', options, disabled: true }, attachTo: document.body })
    await disabled.findAll('.lradio__dot')[1].trigger('click')
    expect(disabled.emitted('update:modelValue')).toBeUndefined()
    disabled.unmount()
  })
})
