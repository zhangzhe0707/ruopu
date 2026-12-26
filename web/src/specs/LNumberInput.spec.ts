import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LNumberInput from '@design/ui/LNumberInput.vue'

describe('LNumberInput', () => {
  it('清空输入抛 null 而不是 0', async () => {
    const wrapper = mount(LNumberInput, { props: { modelValue: 12 } })
    const input = wrapper.get('input')
    await input.setValue('')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([null])
  })

  it('越界不夹紧：保留输入并标记非法', async () => {
    const wrapper = mount(LNumberInput, { props: { modelValue: 5, min: 0, max: 10 } })
    const input = wrapper.get('input')
    await input.setValue('99')
    await input.trigger('blur')
    expect(wrapper.get('input').element.value).toBe('99')
    expect(wrapper.get('input').attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('[role="alert"]').text()).toContain('0–10')
  })

  it('失焦按精度归一，并在合法时抛值', async () => {
    const wrapper = mount(LNumberInput, { props: { modelValue: null, precision: 2 } })
    const input = wrapper.get('input')
    await input.setValue('3.14159')
    await input.trigger('blur')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([3.14])
    expect(input.element.value).toBe('3.14')
  })
})
