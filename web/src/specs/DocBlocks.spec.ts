import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DocBlocks, { type DocBlockRow } from '@/components/DocBlocks.vue'

const rows: DocBlockRow[] = [
  { ordinal: 0, kind: 'heading', level: 2, text: '第一章', page: 1, paragraph: 0 },
  { ordinal: 1, kind: 'paragraph', level: null, text: '正文内容', page: 1, paragraph: 1 },
  { ordinal: 2, kind: 'table', level: null, text: '供应商表摘要', page: 2, paragraph: null },
  { ordinal: 3, kind: 'image', level: null, text: '流程图说明', page: 2, paragraph: null },
]

describe('DocBlocks', () => {
  it('按 kind 还原标题层级，段落与图注各自成块', () => {
    const wrapper = mount(DocBlocks, { props: { blocks: rows } })
    expect(wrapper.find('h2').text()).toBe('第一章')
    expect(wrapper.findAll('.block')).toHaveLength(4)
    expect(wrapper.find('figcaption').text()).toBe('流程图说明')
  })

  it('表格块提示去「表格」页看网格，并带页码与序号', () => {
    const wrapper = mount(DocBlocks, { props: { blocks: rows } })
    const table = wrapper.find('.block--table')
    expect(table.text()).toContain('见「表格」页')
    expect(table.text()).toContain('第 2 页')
    expect(table.attributes('id')).toBe('block-2')
  })

  it('高亮块带 is-target，其他块不带；空列表给出说明', () => {
    const wrapper = mount(DocBlocks, { props: { blocks: rows, highlight: 1 } })
    expect(wrapper.find('#block-1').classes()).toContain('is-target')
    expect(wrapper.find('#block-0').classes()).not.toContain('is-target')

    const empty = mount(DocBlocks, { props: { blocks: [] } })
    expect(empty.find('.blocks__empty').exists()).toBe(true)
  })
})
