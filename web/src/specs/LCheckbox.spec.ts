import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LCheckbox from '@design/ui/LCheckbox.vue'

describe('LCheckbox', () => {
  it('点击后向上抛出布尔值', async () => {
    const wrapper = mount(LCheckbox, { props: { modelValue: false }, attachTo: document.body })
    await wrapper.find('.lcheck__box').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([true])
    wrapper.unmount()
  })

  it('禁用时点击不产生更新，标签仍渲染', async () => {
    const wrapper = mount(LCheckbox, { props: { disabled: true, label: '记住我' }, attachTo: document.body })
    await wrapper.find('.lcheck__box').trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.find('.lcheck__label').text()).toBe('记住我')
    wrapper.unmount()
  })
})
