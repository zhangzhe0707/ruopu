import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LBreadcrumb from '@design/ui/LBreadcrumb.vue'

const stubs = { RouterLink: { props: ['to'], template: '<a><slot /></a>' } }

describe('LBreadcrumb', () => {
  it('有 to 的项渲染为链接，末项标记当前页', () => {
    const wrapper = mount(LBreadcrumb, {
      props: {
        items: [
          { label: '首页', to: '/' },
          { label: '知识库', to: '/knowledge' },
          { label: '合同.pdf' },
        ],
      },
      global: { stubs },
    })
    expect(wrapper.findAll('a')).toHaveLength(2)
    const current = wrapper.find('.lcrumb__current')
    expect(current.text()).toBe('合同.pdf')
    expect(current.attributes('aria-current')).toBe('page')
  })

  it('分隔符数量为项数减一，dense 加紧凑类', () => {
    const wrapper = mount(LBreadcrumb, {
      props: { items: [{ label: 'A', to: '/a' }, { label: 'B' }], dense: true },
      global: { stubs },
    })
    expect(wrapper.findAll('.lcrumb__sep')).toHaveLength(1)
    expect(wrapper.classes()).toContain('is-dense')
    expect(wrapper.attributes('aria-label')).toBe('位置')
  })
})
