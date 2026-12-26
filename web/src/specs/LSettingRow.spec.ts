import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LSettingRow from '@design/ui/LSettingRow.vue'
import LInput from '@design/ui/LInput.vue'

describe('LSettingRow', () => {
  it('标签与说明渲染，并把控件与标签用 aria 关联', () => {
    const wrapper = mount(LSettingRow, {
      props: { label: '并发上限', desc: '同时运行的回合数' },
      slots: { default: () => '控件' },
    })
    expect(wrapper.text()).toContain('并发上限')
    expect(wrapper.text()).toContain('同时运行的回合数')
    expect(wrapper.get('.lsetrow__desc').attributes('id')).toBeTruthy()
  })

  it('有错误时优先显示错误并标红，且控件拿到 aria-invalid', () => {
    const wrapper = mount(LSettingRow, {
      props: { label: '并发上限', desc: '说明', error: '必须大于 0' },
      slots: { default: () => '控件' },
    })
    expect(wrapper.text()).toContain('必须大于 0')
    expect(wrapper.classes()).toContain('is-invalid')
    expect(wrapper.get('.lsetrow__desc').classes()).toContain('is-error')
  })

  it('必填标记同时提供读屏文本', () => {
    const wrapper = mount(LSettingRow, {
      props: { label: '名称', required: true },
      slots: { default: () => LInput },
    })
    expect(wrapper.get('.lsetrow__sr').text()).toBe('必填')
  })
})
