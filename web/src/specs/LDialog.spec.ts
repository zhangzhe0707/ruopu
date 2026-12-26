import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import LDialog from '@design/ui/LDialog.vue'

describe('LDialog', () => {
  it('打开时渲染标题、描述、正文与底部插槽', async () => {
    mount(LDialog, {
      props: { modelValue: true, title: '新建租户', description: '仅元数据' },
      slots: { default: '<p class="body-x">表单</p>', footer: '<button class="foot-x">保存</button>' },
      attachTo: document.body,
    })
    await nextTick()
    expect(document.body.textContent).toContain('新建租户')
    expect(document.body.textContent).toContain('仅元数据')
    expect(document.querySelector('.body-x')).not.toBeNull()
    expect(document.querySelector('.foot-x')).not.toBeNull()
  })

  it('关闭时不渲染内容，也没有底部节点', async () => {
    mount(LDialog, { props: { modelValue: false, title: '不应出现' }, slots: { default: '<p class="body-y">x</p>' }, attachTo: document.body })
    await nextTick()
    expect(document.querySelector('.body-y')).toBeNull()
    expect(document.body.textContent).not.toContain('不应出现')
  })
})
