import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LDropzone from '@design/ui/LDropzone.vue'

function dropEvent(files: File[]) {
  return { dataTransfer: { files } }
}

describe('LDropzone', () => {
  it('拖入文件时抛出 File 列表', async () => {
    const wrapper = mount(LDropzone)
    const file = new File(['hello'], 'a.txt', { type: 'text/plain' })
    await wrapper.trigger('drop', dropEvent([file]))
    const emitted = wrapper.emitted('files')?.[0] as [File[]]
    expect(emitted[0]).toHaveLength(1)
    expect(emitted[0][0].name).toBe('a.txt')
  })

  it('禁用时不接受拖入，且对读屏声明 disabled', async () => {
    const wrapper = mount(LDropzone, { props: { disabled: true, hint: '仅支持 pdf' } })
    expect(wrapper.attributes('aria-disabled')).toBe('true')
    expect(wrapper.find('.ldrop__hint').text()).toBe('仅支持 pdf')
    await wrapper.trigger('drop', dropEvent([new File(['x'], 'b.txt')]))
    expect(wrapper.emitted('files')).toBeUndefined()
  })
})
