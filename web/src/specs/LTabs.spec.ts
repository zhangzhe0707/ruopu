import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import LTabs from '@design/ui/LTabs.vue'

const items = [
  { key: 'blocks', label: '正文' },
  { key: 'tables', label: '表格', hint: '2' },
]

describe('LTabs', () => {
  it('只渲染当前面板内容，触发器显示提示数', () => {
    const wrapper = mount(LTabs, {
      props: { modelValue: 'blocks', items },
      slots: { blocks: '段落正文', tables: '表格网格' },
      attachTo: document.body,
    })
    expect(wrapper.text()).toContain('段落正文')
    expect(wrapper.text()).not.toContain('表格网格')
    expect(wrapper.find('.ltabs__hint').text()).toBe('2')
    wrapper.unmount()
  })

  it('切换触发器时抛出该 key（reka 在 mousedown 上激活）', async () => {
    const wrapper = mount(LTabs, {
      props: { modelValue: 'blocks', items },
      slots: { blocks: 'A', tables: 'B' },
      attachTo: document.body,
    })
    await wrapper.findAll('.ltabs__trigger')[1].trigger('mousedown')
    await nextTick()
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['tables'])
    wrapper.unmount()
  })
})
