import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import LDrawer from '@design/ui/LDrawer.vue'

describe('LDrawer', () => {
  it('打开时按宽度渲染，正文与底部都在', async () => {
    mount(LDrawer, {
      props: { modelValue: true, title: '会话记录', width: 520 },
      slots: { default: '<p class="drawer-body">消息</p>', footer: '<button class="drawer-foot">关闭</button>' },
      attachTo: document.body,
    })
    await nextTick()
    const panel = document.querySelector('.ldrawer') as HTMLElement | null
    expect(panel).not.toBeNull()
    expect(panel?.getAttribute('style')).toContain('width: 520px')
    expect(document.querySelector('.drawer-body')).not.toBeNull()
    expect(document.querySelector('.drawer-foot')).not.toBeNull()
  })

  it('关闭时不渲染正文', async () => {
    mount(LDrawer, { props: { modelValue: false, title: '隐藏' }, slots: { default: '<p class="drawer-off">x</p>' }, attachTo: document.body })
    await nextTick()
    expect(document.querySelector('.drawer-off')).toBeNull()
  })
})
