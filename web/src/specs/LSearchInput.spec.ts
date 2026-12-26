import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import LSearchInput from '@design/ui/LSearchInput.vue'

describe('LSearchInput', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  it('输入去抖后抛值，不回写 props', async () => {
    const wrapper = mount(LSearchInput, { props: { modelValue: '', label: '搜索文档', delay: 200 } })
    await wrapper.get('input').setValue('合同')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    vi.advanceTimersByTime(200)
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['合同'])
    vi.useRealTimers()
  })

  it('回车立即提交并绕过去抖', async () => {
    const wrapper = mount(LSearchInput, { props: { modelValue: '', label: '搜索文档' } })
    await wrapper.get('input').setValue('审计')
    await wrapper.get('input').trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('submit')?.[0]).toEqual(['审计'])
    vi.useRealTimers()
  })

  it('有值时出现清除按钮，点击后清空并提交', async () => {
    const wrapper = mount(LSearchInput, { props: { modelValue: 'abc', label: '搜索' } })
    const clear = wrapper.get('[aria-label="清除搜索"]')
    await clear.trigger('click')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
    expect(wrapper.emitted('submit')?.at(-1)).toEqual([''])
    vi.useRealTimers()
  })

  // DEF-09：输入后立刻点页面上的「检索」按钮，此时去抖还没到点。
  // flush 必须同步把当前输入交给父组件并返回，否则按钮读到的是空串。
  it('flush 在去抖窗口内同步抛值并返回当前输入', async () => {
    const wrapper = mount(LSearchInput, { props: { modelValue: '', label: '搜索', delay: 300 } })
    await wrapper.get('input').setValue('报销')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    const value = (wrapper.vm as unknown as { flush: () => string }).flush()
    expect(value).toBe('报销')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['报销'])
    // flush 不能触发 submit：按钮自己会发起检索，否则会同一次点击查两遍
    expect(wrapper.emitted('submit')).toBeUndefined()
    // 定时器已被取消，推进时间不应出现第二次抛值
    vi.advanceTimersByTime(300)
    expect(wrapper.emitted('update:modelValue')).toHaveLength(1)
    vi.useRealTimers()
  })

  it('flush 没有新输入时不重复抛值', async () => {
    const wrapper = mount(LSearchInput, { props: { modelValue: '已有', label: '搜索' } })
    expect((wrapper.vm as unknown as { flush: () => string }).flush()).toBe('已有')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    vi.useRealTimers()
  })
})
