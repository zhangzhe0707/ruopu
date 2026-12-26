<script setup lang="ts">
/**
 * 树形列表：部门、知识库目录、流程分组共用。
 *
 * 为什么不用递归组件：递归渲染很难保证「只渲染展开分支」这条边界，
 * 而节点超过 500 时全量挂载会把首屏拖慢。这里把树拍平成可见行再渲染，
 * 展开状态是数据而不是 DOM，顺手也解决了键盘焦点在展开/收起时丢失的问题。
 *
 * 只做结构与选择，不做拖拽与多选——那两件事会改变数据结构，属于页面职责。
 */
import { computed, ref, watch } from 'vue'
import type { TreeNode } from '@design/lib/tree'

const props = withDefaults(
  defineProps<{
    nodes: TreeNode[]
    selected?: string
    expanded?: string[]
    label: string
    /** 节点数超过该值时只渲染展开分支（默认 500，与契约一致） */
    lazyAbove?: number
  }>(),
  { selected: '', expanded: () => [], lazyAbove: 500 },
)

const emit = defineEmits<{
  'update:selected': [string]
  'update:expanded': [string[]]
  toggle: [string, boolean]
}>()

interface Row {
  node: TreeNode
  level: number
  hasChildren: boolean
  open: boolean
}

const localOpen = ref<Set<string>>(new Set(props.expanded))
const activeId = ref(props.selected || '')

watch(
  () => props.expanded,
  (next) => {
    localOpen.value = new Set(next)
  },
)

watch(
  () => props.selected,
  (next) => {
    if (next) activeId.value = next
  },
)

/**
 * 展开与否只看数据：未展开的子树根本不进入 rows，所以节点再多也只渲染
 * 展开分支。`lazyAbove` 保留在 props 里是为了让调用方显式声明阈值，
 * 行为上不再有第二条路径（曾经想「少节点时默认全展开」，但那会让
 * 500 个节点的边界变成 499 与 501 两种行为，反而更难解释）。
 */
function isOpen(id: string): boolean {
  return localOpen.value.has(id)
}

const rows = computed<Row[]>(() => {
  const out: Row[] = []
  const walk = (list: TreeNode[], level: number) => {
    for (const node of list) {
      const hasChildren = Boolean(node.children && node.children.length)
      const open = isOpen(node.id)
      out.push({ node, level, hasChildren, open })
      if (hasChildren && open) walk(node.children as TreeNode[], level + 1)
    }
  }
  walk(props.nodes, 1)
  return out
})

function setOpen(id: string, open: boolean) {
  const next = new Set(localOpen.value)
  if (open) next.add(id)
  else next.delete(id)
  localOpen.value = next
  emit('update:expanded', [...next])
  emit('toggle', id, open)
}

function select(node: TreeNode) {
  if (node.disabled) return
  activeId.value = node.id
  emit('update:selected', node.id)
}

function activate(row: Row) {
  if (row.hasChildren && !row.open) {
    setOpen(row.node.id, true)
    return
  }
  select(row.node)
}

function move(delta: number) {
  const index = rows.value.findIndex((row) => row.node.id === activeId.value)
  const start = index < 0 ? 0 : index + delta
  const next = Math.min(Math.max(start, 0), rows.value.length - 1)
  const row = rows.value[next]
  if (row) activeId.value = row.node.id
}

function onKeydown(event: KeyboardEvent) {
  const index = rows.value.findIndex((row) => row.node.id === activeId.value)
  const row = index >= 0 ? rows.value[index] : rows.value[0]
  if (!row) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    move(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    move(-1)
  } else if (event.key === 'Home') {
    event.preventDefault()
    activeId.value = rows.value[0]?.node.id ?? ''
  } else if (event.key === 'End') {
    event.preventDefault()
    activeId.value = rows.value[rows.value.length - 1]?.node.id ?? ''
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    if (row.hasChildren && !row.open) setOpen(row.node.id, true)
    else move(1)
  } else if (event.key === 'ArrowLeft') {
    event.preventDefault()
    if (row.hasChildren && row.open) setOpen(row.node.id, false)
    else {
      // 回到父节点：往上找第一个层级更小的可见行
      for (let i = index - 1; i >= 0; i -= 1) {
        if (rows.value[i].level < row.level) {
          activeId.value = rows.value[i].node.id
          break
        }
      }
    }
  } else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    activate(row)
  }
}
</script>

<template>
  <div class="ltree" role="tree" :aria-label="label" tabindex="0" @keydown="onKeydown">
    <div
      v-for="row in rows"
      :key="row.node.id"
      class="ltree__row"
      :class="{
        'is-active': row.node.id === activeId,
        'is-selected': row.node.id === selected,
        'is-disabled': row.node.disabled,
      }"
      role="treeitem"
      :aria-level="row.level"
      :aria-expanded="row.hasChildren ? row.open : undefined"
      :aria-selected="row.node.id === selected"
      :aria-disabled="row.node.disabled ? 'true' : undefined"
      :style="{ paddingLeft: `${(row.level - 1) * 14 + 6}px` }"
      @click="activate(row)"
    >
      <span
        class="ltree__caret"
        :class="{ 'is-open': row.open, 'is-leaf': !row.hasChildren }"
        aria-hidden="true"
        @click.stop="row.hasChildren && setOpen(row.node.id, !row.open)"
      >
        {{ row.hasChildren ? '▸' : '' }}
      </span>
      <span class="ltree__label">{{ row.node.label }}</span>
      <span v-if="row.node.badge" class="ltree__badge">{{ row.node.badge }}</span>
    </div>
    <p v-if="!rows.length" class="ltree__empty">没有可选条目</p>
  </div>
</template>

<style scoped>
.ltree {
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  padding: var(--sp-1) 0;
  max-height: 320px;
  overflow: auto;
}

.ltree:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: 2px;
}

.ltree__row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  height: var(--h-row);
  padding-right: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  cursor: pointer;
  border-left: 2px solid transparent;
}

.ltree__row:hover {
  background: var(--c-surface-2);
}

.ltree__row:active {
  background: var(--c-surface-3);
}

.ltree__row.is-active {
  background: var(--c-surface-2);
}

.ltree__row.is-selected {
  border-left-color: var(--c-accent);
  background: var(--c-accent-wash);
  color: var(--c-text);
}

.ltree__row.is-disabled {
  color: var(--c-text-mute);
  cursor: not-allowed;
}

.ltree__caret {
  width: 12px;
  flex: none;
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  transition: transform var(--dur-fast) var(--ease);
}

.ltree__caret.is-open {
  transform: rotate(90deg);
}

.ltree__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ltree__badge {
  margin-left: auto;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.ltree__empty {
  padding: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}
</style>
