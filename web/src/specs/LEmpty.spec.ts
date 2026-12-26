import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LEmpty from '@design/ui/LEmpty.vue'

describe('LEmpty', () => {
  it('默认文案为暂无内容，无提示时不渲染提示段', () => {
    const wrapper = mount(LEmpty)
    expect(wrapper.find('.lempty__title').text()).toBe('暂无内容')
    expect(wrapper.find('.lempty__hint').exists()).toBe(false)
  })

  it('提示与下一步动作按插槽渲染', () => {
    const wrapper = mount(LEmpty, {
      props: { title: '还没有文档', hint: '支持 md / txt / pdf' },
      slots: { default: '<button>上传</button>' },
    })
    expect(wrapper.find('.lempty__hint').text()).toBe('支持 md / txt / pdf')
    expect(wrapper.find('.lempty__action button').exists()).toBe(true)
  })
})
