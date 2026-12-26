import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LTagInput from '@design/ui/LTagInput.vue'

describe('LTagInput', () => {
  it('回车成词，重复项被拒绝并给出原因', async () => {
    const wrapper = mount(LTagInput, { props: { modelValue: ['a'], label: '变量名' } })
    const input = wrapper.get('input')
    await input.setValue('b')
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([['a', 'b']])
    await input.setValue('a')
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.get('[role="alert"]').text()).toContain('已存在')
    expect(wrapper.emitted('update:modelValue')).toHaveLength(1)
  })

  it('超过上限拒绝新增', async () => {
    const wrapper = mount(LTagInput, { props: { modelValue: ['a'], max: 1, label: '标签' } })
    expect(wrapper.get('input').attributes('disabled')).toBeDefined()
    expect(wrapper.get('input').attributes('placeholder')).toContain('已达上限')
  })

  it('退格删除末项，× 按钮带可读名', async () => {
    const wrapper = mount(LTagInput, { props: { modelValue: ['a', 'b'], label: '标签' } })
    await wrapper.get('input').trigger('keydown', { key: 'Backspace' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([['a']])
    expect(wrapper.find('[aria-label="移除 a"]').exists()).toBe(true)
  })
})
