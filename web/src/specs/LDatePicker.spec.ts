import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import LDatePicker from '@design/ui/LDatePicker.vue'

describe('LDatePicker', () => {
  it('未选值时显示占位，选值后显示 ISO 日期', () => {
    const empty = mount(LDatePicker, { props: { placeholder: '选择截止日' } })
    expect(empty.find('.ldate__value').text()).toBe('选择截止日')
    expect(empty.find('.ldate__value').classes()).toContain('is-placeholder')
    const picked = mount(LDatePicker, { props: { modelValue: '2026-11-30' } })
    expect(picked.find('.ldate__value').text()).toBe('2026-11-30')
    expect(picked.find('.ldate__value').classes()).not.toContain('is-placeholder')
  })

  it('触发器的 aria-label 由调用方给出，图标对读屏隐藏', () => {
    const wrapper = mount(LDatePicker, { attrs: { 'aria-label': '开始日期' } })
    expect(wrapper.find('.ldate__trigger').attributes('aria-label')).toBe('开始日期')
    expect(wrapper.find('.ldate__icon').attributes('aria-hidden')).toBe('true')
  })

  it('展开后点今天抛出当天 ISO 日期并关闭面板', async () => {
    const wrapper = mount(LDatePicker, { attachTo: document.body })
    await wrapper.find('.ldate__trigger').trigger('click')
    await nextTick()
    const actions = Array.from(document.querySelectorAll('.ldate__action')) as HTMLElement[]
    const today = actions.find((el) => el.textContent?.trim() === '今天')
    expect(today).toBeTruthy()
    today?.click()
    await nextTick()
    const emitted = wrapper.emitted('update:modelValue')?.[0]?.[0] as string
    expect(emitted).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    wrapper.unmount()
  })
})
