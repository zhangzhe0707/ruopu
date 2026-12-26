import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTextarea from '@design/ui/LTextarea.vue'

describe('LTextarea', () => {
  it('输入时抛出字符串值，rows 生效', async () => {
    const wrapper = mount(LTextarea, { props: { rows: 5 } })
    const area = wrapper.find('textarea')
    expect(area.attributes('rows')).toBe('5')
    await area.setValue('第一行\n第二行')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['第一行\n第二行'])
  })

  it('invalid 与 mono 各自加类，禁用时透传到元素', () => {
    const wrapper = mount(LTextarea, { props: { invalid: true, mono: true, disabled: true } })
    expect(wrapper.classes()).toEqual(expect.arrayContaining(['is-invalid', 'is-mono']))
    expect(wrapper.find('textarea').attributes('disabled')).toBeDefined()
  })
})
