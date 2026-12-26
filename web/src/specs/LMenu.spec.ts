import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import LMenu from '@design/ui/LMenu.vue'

describe('LMenu', () => {
  it('无 trigger 插槽时渲染默认省略号触发器，不出现按钮套按钮', () => {
    const wrapper = mount(LMenu, { props: { items: [{ key: 'open', label: '打开' }] }, attachTo: document.body })
    const trigger = wrapper.find('.lmenu__trigger')
    expect(trigger.exists()).toBe(true)
    expect(trigger.attributes('aria-label')).toBe('打开菜单')
    expect(wrapper.findAll('button button')).toHaveLength(0)
    wrapper.unmount()
  })

  it('传入自定义触发器时以其为按钮本体', () => {
    const wrapper = mount(LMenu, {
      props: { items: [{ key: 'open', label: '打开' }] },
      slots: { trigger: '<button class="mine">更多</button>' },
      attachTo: document.body,
    })
    expect(wrapper.find('button.mine').exists()).toBe(true)
    expect(wrapper.findAll('button button')).toHaveLength(0)
    wrapper.unmount()
  })

  it('展开后列出条目，危险项单独标类', async () => {
    const wrapper = mount(LMenu, {
      props: {
        items: [
          { key: 'open', label: '打开任务' },
          { key: 'delete', label: '删除', danger: true, separator: true },
        ],
      },
      attachTo: document.body,
    })
    await wrapper.find('.lmenu__trigger').trigger('click')
    await nextTick()
    const labels = Array.from(document.querySelectorAll('.lmenu__label')).map((el) => el.textContent)
    expect(labels).toContain('打开任务')
    expect(document.querySelectorAll('.lmenu__item.is-danger')).toHaveLength(1)
    wrapper.unmount()
  })
})
