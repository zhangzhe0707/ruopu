/**
 * 无障碍契约的回归用例。
 *
 * 这里只验证「结构正确」——标签/提示/错误与控件的 id 关系、表头的 scope、
 * 筛选控件的语义。焦点顺序、读屏朗读、对比度不在单测能证明的范围内。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LTable from '@design/ui/LTable.vue'
import LTextarea from '@design/ui/LTextarea.vue'

function fieldWith(props: Record<string, unknown>, inputProps: Record<string, unknown> = {}) {
  return mount(
    defineComponent({
      components: { LField, LInput },
      setup: () => () =>
        h(LField, props, { default: () => h(LInput, { modelValue: '', ...inputProps }) }),
    }),
  )
}

describe('LField + LInput 的可访问名与错误关联', () => {
  it('输入框通过 aria-labelledby 指向字段标签', () => {
    const wrapper = fieldWith({ label: '租户名称' })
    const input = wrapper.find('input')
    const labelId = wrapper.find('.lfield__label').attributes('id')
    expect(labelId).toBeTruthy()
    expect(input.attributes('aria-labelledby')).toBe(labelId)
  })

  it('错误文本被 aria-describedby 关联，并标记 aria-invalid', () => {
    const wrapper = fieldWith({ label: '邮箱', error: '邮箱格式不正确' })
    const input = wrapper.find('input')
    const error = wrapper.find('.lfield__error')
    expect(error.attributes('id')).toBeTruthy()
    expect(input.attributes('aria-describedby')).toBe(error.attributes('id'))
    expect(input.attributes('aria-invalid')).toBe('true')
    // 错误出现即播报
    expect(error.attributes('role')).toBe('alert')
  })

  it('只有提示时指向提示，且不标记无效', () => {
    const wrapper = fieldWith({ label: '密码', hint: '至少 10 位' })
    const input = wrapper.find('input')
    expect(input.attributes('aria-describedby')).toBe(wrapper.find('.lfield__hint').attributes('id'))
    expect(input.attributes('aria-invalid')).toBeUndefined()
  })

  it('必填字段输出 aria-required，并给出可朗读的「必填」', () => {
    const wrapper = fieldWith({ label: '团队名称', required: true })
    expect(wrapper.find('input').attributes('aria-required')).toBe('true')
    expect(wrapper.text()).toContain('必填')
  })

  it('显式传入 aria-label 时能落到 input 上（不依赖 LField）', () => {
    const wrapper = mount(LInput, { props: { modelValue: '' }, attrs: { 'aria-label': '搜索' } })
    expect(wrapper.find('input').attributes('aria-label')).toBe('搜索')
  })

  it('多行文本同样继承标签与错误关联', () => {
    const wrapper = mount(
      defineComponent({
        components: { LField, LTextarea },
        setup: () => () =>
          h(LField, { label: '任务说明', error: '不能为空' }, {
            default: () => h(LTextarea, { modelValue: '' }),
          }),
      }),
    )
    const area = wrapper.find('textarea')
    expect(area.attributes('aria-labelledby')).toBe(wrapper.find('.lfield__label').attributes('id'))
    expect(area.attributes('aria-describedby')).toBe(wrapper.find('.lfield__error').attributes('id'))
    expect(area.attributes('aria-invalid')).toBe('true')
  })

  it('下拉选择的触发器拿到字段名（不再是「已选择 xxx」孤零零一个值）', () => {
    const wrapper = mount(
      defineComponent({
        components: { LField, LSelect },
        setup: () => () =>
          h(LField, { label: '模型来源' }, {
            default: () =>
              h(LSelect, {
                modelValue: 'a',
                options: [{ label: '甲', value: 'a' }],
              }),
          }),
      }),
    )
    const trigger = wrapper.find('[role="combobox"]')
    expect(trigger.exists()).toBe(true)
    expect(trigger.attributes('aria-labelledby')).toBe(wrapper.find('.lfield__label').attributes('id'))
  })
})

describe('LTable 语义', () => {
  it('表头带 scope，表格有可访问名', () => {
    const wrapper = mount(LTable, {
      props: {
        label: '任务列表',
        columns: [{ key: 'name', title: '名称' }],
        rows: [{ id: 'a', name: '甲' }],
      },
    })
    expect(wrapper.find('table').attributes('aria-label')).toBe('任务列表')
    expect(wrapper.find('th').attributes('scope')).toBe('col')
  })
})

describe('LSegmented 语义', () => {
  const options = [
    { label: '全部', value: 'all' },
    { label: '进行中', value: 'active' },
  ]

  it('筛选模式下是 group + aria-pressed，而不是假的 tablist', () => {
    const wrapper = mount(LSegmented, {
      props: { modelValue: 'all', options, mode: 'filter', label: '任务筛选' },
    })
    expect(wrapper.attributes('role')).toBe('group')
    expect(wrapper.attributes('aria-label')).toBe('任务筛选')
    expect(wrapper.findAll('button')[0].attributes('aria-pressed')).toBe('true')
  })

  it('面板切换模式仍是 tablist/tab', () => {
    const wrapper = mount(LSegmented, { props: { modelValue: 'all', options, label: '分区' } })
    expect(wrapper.attributes('role')).toBe('tablist')
    expect(wrapper.findAll('button')[0].attributes('role')).toBe('tab')
  })
})
