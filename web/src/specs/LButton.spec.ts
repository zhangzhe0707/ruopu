import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LButton from '@design/ui/LButton.vue'

describe('LButton', () => {
  it('渲染插槽内容并带上变体与尺寸类', () => {
    const wrapper = mount(LButton, {
      props: { variant: 'solid', size: 'sm' },
      slots: { default: '保存' },
    })
    expect(wrapper.text()).toContain('保存')
    expect(wrapper.classes()).toContain('lbtn--solid')
    expect(wrapper.classes()).toContain('lbtn--sm')
  })

  it('loading 时禁用按钮并显示加载环', () => {
    const wrapper = mount(LButton, { props: { loading: true }, slots: { default: '执行' } })
    expect(wrapper.attributes('disabled')).toBeDefined()
    expect(wrapper.find('.lbtn__spin').exists()).toBe(true)
  })

  it('点击时向上派发原生 click 事件', async () => {
    const wrapper = mount(LButton, { slots: { default: '点我' } })
    await wrapper.trigger('click')
    expect(wrapper.emitted('click')).toBeTruthy()
  })
})
