import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LInput from '@design/ui/LInput.vue'

describe('LInput', () => {
  it('输入与回车分别抛出事件', async () => {
    const wrapper = mount(LInput, { props: { modelValue: '' } })
    const input = wrapper.find('input')
    await input.setValue('合同')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['合同'])
    await input.trigger('keydown.enter')
    expect(wrapper.emitted('enter')).toBeTruthy()
  })

  it('透传属性落在 input 上，而不是外层 label', () => {
    const wrapper = mount(LInput, { attrs: { 'aria-label': '搜索文档', id: 'q' } })
    const input = wrapper.find('input')
    expect(input.attributes('aria-label')).toBe('搜索文档')
    expect(input.attributes('id')).toBe('q')
    expect(wrapper.attributes('aria-label')).toBeUndefined()
  })

  it('invalid 时加类并输出 aria-invalid=true，禁用时不输出', () => {
    const wrapper = mount(LInput, { props: { invalid: true } })
    expect(wrapper.classes()).toContain('is-invalid')
    expect(wrapper.find('input').attributes('aria-invalid')).toBe('true')
    const clean = mount(LInput)
    expect(clean.find('input').attributes('aria-invalid')).toBeUndefined()
    expect(clean.classes()).not.toContain('is-invalid')
  })
})
