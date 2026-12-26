import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import OnboardingChecklist from '@/components/OnboardingChecklist.vue'

describe('OnboardingChecklist', () => {
  it('备用通道时第二格未完成，并给出「去完成」', () => {
    const wrapper = mount(OnboardingChecklist, {
      props: { initialized: true, channelKind: 'stub', documents: 0 },
    })
    const rows = wrapper.findAll('.onb__step')
    expect(rows).toHaveLength(3)
    expect(rows[0].classes()).toContain('is-done')
    expect(rows[1].classes()).not.toContain('is-done')
    expect(rows[1].text()).toContain('备用通道')
  })

  it('三格全绿后自动折叠成一行', async () => {
    const wrapper = mount(OnboardingChecklist, {
      props: { initialized: true, channelKind: 'platform', documents: 2 },
    })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.onb__list').exists()).toBe(false)
    expect(wrapper.get('.onb__done').text()).toContain('三步都完成了')
  })

  it('点击「去完成」抛出目标路径', () => {
    const wrapper = mount(OnboardingChecklist, {
      props: { initialized: true, channelKind: 'stub', documents: 1 },
    })
    const buttons = wrapper.findAll('button')
    const go = buttons.find((btn) => btn.text() === '去完成')
    void go?.trigger('click')
    expect(wrapper.emitted('go')?.[0]).toEqual(['/models'])
  })
})
