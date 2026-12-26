import { describe, expect, it } from 'vitest'
import { h } from 'vue'
import { mount } from '@vue/test-utils'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'

describe('LField', () => {
  it('标签通过 aria-labelledby 关联到真实输入框，必填同时给出语言形式', () => {
    const wrapper = mount(LField, {
      props: { label: '团队名称', required: true },
      slots: { default: () => h(LInput, { modelValue: 'Ruopu' }) },
    })
    const label = wrapper.find('.lfield__label')
    const input = wrapper.find('input')
    expect(input.attributes('aria-labelledby')).toBe(label.attributes('id'))
    expect(input.attributes('aria-required')).toBe('true')
    expect(wrapper.find('.lfield__sr').text()).toContain('必填')
  })

  it('错误以 role=alert 播报并成为输入框的描述，提示被错误顶替', () => {
    const wrapper = mount(LField, {
      props: { label: '邮箱', hint: '用于登录', error: '格式不正确' },
      slots: { default: () => h(LInput, { modelValue: '' }) },
    })
    const error = wrapper.find('.lfield__error')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toBe('格式不正确')
    expect(wrapper.find('.lfield__hint').exists()).toBe(false)
    expect(wrapper.find('input').attributes('aria-describedby')).toBe(error.attributes('id'))
    expect(wrapper.find('input').attributes('aria-invalid')).toBe('true')
  })

  it('name 渲染成 data-field，供提交失败时定位控件', () => {
    const withName = mount(LField, {
      props: { label: '邮箱', name: 'email' },
      slots: { default: () => h(LInput, { modelValue: '' }) },
    })
    expect(withName.attributes('data-field')).toBe('email')

    const withoutName = mount(LField, {
      props: { label: '邮箱' },
      slots: { default: () => h(LInput, { modelValue: '' }) },
    })
    // 没有字段名时不能渲染空 data-field，否则 focusField 会误命中
    expect(withoutName.attributes('data-field')).toBeUndefined()
  })
})
