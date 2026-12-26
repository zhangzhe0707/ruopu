import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LSelect from '@design/ui/LSelect.vue'

const options = [
  { label: '主模型', value: 'primary' },
  { label: '备用', value: 'backup', hint: 'stub' },
]

describe('LSelect', () => {
  it('未选中时显示占位并标为占位样式', () => {
    const empty = mount(LSelect, { props: { options, placeholder: '请选择渠道' } })
    expect(empty.text()).toContain('请选择渠道')
    expect(empty.find('.lselect__value').classes()).toContain('is-placeholder')
  })

  it('已选中时显示选项标签而不是占位符（关闭态也要正确）', () => {
    const picked = mount(LSelect, { props: { options, modelValue: 'primary' } })
    expect(picked.text()).toContain('主模型')
    expect(picked.text()).not.toContain('请选择')
    expect(picked.find('.lselect__value').classes()).not.toContain('is-placeholder')
  })

  it('值不在 options 里时退回占位，避免显示裸值', () => {
    const unknown = mount(LSelect, { props: { options, modelValue: 'ghost', placeholder: '请选择' } })
    expect(unknown.text()).toContain('请选择')
    expect(unknown.text()).not.toContain('ghost')
  })

  it('aria-label 与 invalid 落在触发器上', () => {
    const wrapper = mount(LSelect, { props: { options, invalid: true }, attrs: { 'aria-label': '模型渠道' } })
    const trigger = wrapper.find('.lselect__trigger')
    expect(trigger.attributes('aria-label')).toBe('模型渠道')
    expect(trigger.attributes('aria-invalid')).toBe('true')
    expect(trigger.classes()).toContain('is-invalid')
  })

  it('触发器是 combobox 按钮，关闭态 aria-expanded=false', () => {
    const wrapper = mount(LSelect, { props: { options } })
    const trigger = wrapper.find('.lselect__trigger')
    expect(trigger.element.tagName).toBe('BUTTON')
    expect(trigger.attributes('role')).toBe('combobox')
    expect(trigger.attributes('aria-expanded')).toBe('false')
  })
})
