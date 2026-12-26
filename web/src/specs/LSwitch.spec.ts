import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LSwitch from '@design/ui/LSwitch.vue'

describe('LSwitch', () => {
  it('点击切换并抛出布尔值', async () => {
    const wrapper = mount(LSwitch, { props: { modelValue: false }, attachTo: document.body })
    await wrapper.find('.lswitch__root').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([true])
    wrapper.unmount()
  })

  it('禁用时不抛出更新，标签走插槽', async () => {
    const wrapper = mount(LSwitch, {
      props: { disabled: true },
      slots: { default: '扫描件走 OCR' },
      attachTo: document.body,
    })
    await wrapper.find('.lswitch__root').trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.find('.lswitch__label').text()).toBe('扫描件走 OCR')
    wrapper.unmount()
  })
})
