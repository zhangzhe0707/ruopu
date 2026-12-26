import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import LLamp from '@design/ui/LLamp.vue'
import LPlateName from '@design/ui/LPlateName.vue'
import LStamp from '@design/ui/LStamp.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LTable from '@design/ui/LTable.vue'

describe('LLamp', () => {
  it('按状态输出对应类名，默认熄灭', () => {
    expect(mount(LLamp).classes()).toContain('lamp--off')
    expect(mount(LLamp, { props: { state: 'ok' } }).classes()).toContain('lamp--ok')
    expect(mount(LLamp, { props: { state: 'fault' } }).classes()).toContain('lamp--fault')
  })

  it('大尺寸与呼吸态分别加类名', () => {
    const wrapper = mount(LLamp, { props: { state: 'live', size: 'lg', pulse: true } })
    expect(wrapper.classes()).toContain('lamp--lg')
    expect(wrapper.classes()).toContain('is-pulse')
  })
})

describe('LPlateName', () => {
  it('同时渲染名称与隔离形态', () => {
    const wrapper = mount(LPlateName, { props: { name: 'ACME', form: '共享库' } })
    expect(wrapper.find('.plate__name').text()).toBe('ACME')
    expect(wrapper.find('.plate__form').text()).toBe('共享库')
  })

  it('没有隔离形态时不渲染该节点', () => {
    expect(mount(LPlateName, { props: { name: 'ACME' } }).find('.plate__form').exists()).toBe(false)
  })
})

describe('LStamp', () => {
  it('默认文案为待签，语气默认信号色', () => {
    const wrapper = mount(LStamp)
    expect(wrapper.text()).toBe('待签')
    expect(wrapper.classes()).toContain('stamp--signal')
  })

  it('可切换为完成语气', () => {
    expect(mount(LStamp, { props: { text: '已签', tone: 'ok' } }).classes()).toContain('stamp--ok')
  })
})

describe('LEtchLabel', () => {
  it('输出刻字类名与文案，支持容器标签', () => {
    const wrapper = mount(LEtchLabel, { props: { text: 'operations', as: 'div' } })
    expect(wrapper.element.tagName).toBe('DIV')
    expect(wrapper.classes()).toContain('etch')
    expect(wrapper.text()).toBe('operations')
  })
})

describe('LTable 珐琅语法', () => {
  const columns = [
    { key: 'time', title: 'TIME', mono: true },
    { key: 'name', title: 'NAME' },
    { key: 'tokens', title: 'TOKENS', mono: true },
  ]
  const rows = [
    { id: 'a', time: '09:42', name: '合同审阅', tokens: 1284 },
    { id: 'b', time: '09:31', name: '周报汇总', tokens: 964 },
  ]

  it('首列始终左对齐，数字列右对齐', () => {
    const wrapper = mount(LTable, { props: { columns, rows } })
    const headers = wrapper.findAll('th')
    // 首列通常是名称：即使是等宽列也保持左对齐，否则整张表看起来错位
    expect(headers[0].classes()).toContain('is-left')
    expect(headers[1].classes()).toContain('is-left')
    expect(headers[2].classes()).toContain('is-right')
  })

  it('currentKey 命中的行带 is-current，其余不带', () => {
    const wrapper = mount(LTable, { props: { columns, rows, currentKey: 'b' } })
    const body = wrapper.findAll('tbody tr')
    expect(body[0].classes()).not.toContain('is-current')
    expect(body[1].classes()).toContain('is-current')
  })
})
