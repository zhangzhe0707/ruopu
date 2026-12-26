import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import LSecretText from '@design/ui/LSecretText.vue'

describe('LSecretText', () => {
  it('默认不显示明文，即使有 value', () => {
    const wrapper = mount(LSecretText, { props: { value: 'sk-live-1234', hint: 'sk-…1234' } })
    expect(wrapper.text()).toContain('sk-…1234')
    expect(wrapper.text()).not.toContain('sk-live-1234')
  })

  it('点击显示后 5 秒自动收回', async () => {
    vi.useFakeTimers()
    const wrapper = mount(LSecretText, { props: { value: 'sk-live-1234', revealable: true } })
    await wrapper.get('button').trigger('click')
    expect(wrapper.text()).toContain('sk-live-1234')
    vi.advanceTimersByTime(5000)
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).not.toContain('sk-live-1234')
    vi.useRealTimers()
  })

  it('没有值时不出复制按钮，避免复制空串', () => {
    const wrapper = mount(LSecretText, { props: { hint: '未保存' } })
    expect(wrapper.find('[aria-label="复制"]').exists()).toBe(false)
  })
})
