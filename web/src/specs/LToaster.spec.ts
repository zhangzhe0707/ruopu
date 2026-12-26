import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import LToaster from '@design/ui/LToaster.vue'
import { dismissToast, toast, useToasts } from '@design/lib/toast'

afterEach(() => {
  for (const item of [...useToasts().items]) dismissToast(item.id)
})

describe('LToaster', () => {
  it('新提示以语气类渲染并带 role=status 容器', async () => {
    const wrapper = mount(LToaster)
    toast('已保存', 'ok', 0)
    await nextTick()
    expect(wrapper.attributes('role')).toBe('status')
    expect(wrapper.find('.ltoast').text()).toContain('已保存')
    expect(wrapper.find('.ltoast').classes()).toContain('ltoast--ok')
    wrapper.unmount()
  })

  it('点击提示即关闭，列表回到空', async () => {
    const wrapper = mount(LToaster)
    toast('稍后重试', 'danger', 0)
    await nextTick()
    await wrapper.find('.ltoast').trigger('click')
    await nextTick()
    expect(wrapper.findAll('.ltoast')).toHaveLength(0)
    wrapper.unmount()
  })
})
