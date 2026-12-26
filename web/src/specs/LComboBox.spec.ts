import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LComboBox from '@design/ui/LComboBox.vue'

const options = [
  { value: 'm1', label: 'deepseek-flash', note: '快速' },
  { value: 'm2', label: 'deepseek-v4-pro', note: '推理' },
]

describe('LComboBox', () => {
  it('已选值直接回填标签，收起时不展开列表', () => {
    const wrapper = mount(LComboBox, {
      props: { modelValue: 'm1', options, label: '模型' },
      attachTo: document.body,
    })
    expect(wrapper.get('input').element.value).toBe('deepseek-flash')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(false)
  })

  it('按 note 也能过滤，无匹配显示 emptyText', async () => {
    const wrapper = mount(LComboBox, { props: { options, label: '模型', emptyText: '没有匹配项' } })
    const input = wrapper.get('input')
    await input.trigger('focus')
    await input.setValue('推理')
    expect(wrapper.findAll('[role="option"]')).toHaveLength(1)
    await input.setValue('zzz')
    expect(wrapper.text()).toContain('没有匹配项')
  })

  it('方向键 + 回车选中，抛 update:modelValue', async () => {
    const wrapper = mount(LComboBox, { props: { options, label: '模型' } })
    const input = wrapper.get('input')
    await input.trigger('focus')
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['m2'])
  })
})
