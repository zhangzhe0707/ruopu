<script setup lang="ts">
/**
 * 流程画布：节点拖拽、端口连线、框选、对齐吸附、缩放平移、复制粘贴、撤销重做。
 * 快捷键：Del 删除 / Ctrl+Z 撤销 / Ctrl+Shift+Z 重做 / Ctrl+C·V 复制粘贴 /
 *         Ctrl+A 全选 / 方向键微移 / +/- 缩放 / Ctrl+0 复位 / Esc 取消连线。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { apiError, client } from '@/api/client'
import { notify } from '@design/lib/toast'

interface NodeDef {
  kind: string
  label: string
  category: string
}

interface FlowNode {
  key: string
  kind: string
  label: string
  config: Record<string, unknown>
  x: number
  y: number
}

interface FlowEdge {
  from: string
  to: string
  condition?: string
}

interface WorkflowItem {
  id: string
  name: string
  mode: string
  step_count: number
}

const GRID = 8
const NODE_W = 176
const NODE_H = 72

const route = useRoute()
const router = useRouter()

const workflows = ref<WorkflowItem[]>([])
const workflowId = ref(String(route.query.workflow ?? ''))
const nodes = ref<FlowNode[]>([])
const edges = ref<FlowEdge[]>([])
const selection = ref<string[]>([])
const nodeDefs = ref<NodeDef[]>([])
const scale = ref(1)
const tx = ref(40)
const ty = ref(40)
const loading = ref(true)
const saving = ref(false)
const running = ref(false)
const dirty = ref(false)
const linkFrom = ref('')
const pointer = ref({ x: 0, y: 0 })
const canvasRef = ref<HTMLElement | null>(null)
const clipboard = ref<FlowNode[]>([])
const past = ref<string[]>([])
const future = ref<string[]>([])
const noticeText = ref('')
const problems = ref<string[]>([])

const dragState = ref<{
  mode: 'none' | 'move' | 'marquee' | 'pan'
  startX: number
  startY: number
  origin: Record<string, { x: number; y: number }>
  marquee?: { x: number; y: number; w: number; h: number }
}>({ mode: 'none', startX: 0, startY: 0, origin: {} })

const spaceDown = ref(false)

const selected = computed(() => nodes.value.filter((node) => selection.value.includes(node.key)))
const single = computed(() => (selected.value.length === 1 ? selected.value[0] : null))
const kindOptions = computed(() =>
  nodeDefs.value.map((item) => ({ value: item.kind, label: item.label })),
)

function snapshot(): string {
  return JSON.stringify({ nodes: nodes.value, edges: edges.value })
}

function remember() {
  past.value.push(snapshot())
  if (past.value.length > 80) past.value.shift()
  future.value = []
  dirty.value = true
}

function restore(raw: string) {
  const data = JSON.parse(raw) as { nodes: FlowNode[]; edges: FlowEdge[] }
  nodes.value = data.nodes
  edges.value = data.edges
  selection.value = []
  dirty.value = true
}

function undo() {
  const last = past.value.pop()
  if (!last) return
  future.value.push(snapshot())
  restore(last)
}

function redo() {
  const next = future.value.pop()
  if (!next) return
  past.value.push(snapshot())
  restore(next)
}

function kindLabel(kind: string): string {
  return nodeDefs.value.find((item) => item.kind === kind)?.label ?? kind
}

function nodeByKey(key: string): FlowNode | undefined {
  return nodes.value.find((node) => node.key === key)
}

function uid(prefix: string): string {
  return `${prefix}_${Math.random().toString(36).slice(2, 8)}`
}

function addNode(kind: string, at?: { x: number; y: number }) {
  remember()
  const def = nodeDefs.value.find((item) => item.kind === kind)
  const offset = nodes.value.length * 12
  nodes.value.push({
    key: uid(kind),
    kind,
    label: def?.label ?? kind,
    config: defaultConfig(kind),
    x: at?.x ?? 80 + offset,
    y: at?.y ?? 80 + offset,
  })
}

function defaultConfig(kind: string): Record<string, unknown> {
  if (kind === 'agent') return { instruction: '', agent_key: 'default' }
  if (kind === 'condition') return { expression: '{{input}} != ""' }
  if (kind === 'human') return { title: '请复核', assignees: [], mode: 'any' }
  if (kind === 'delay') return { seconds: 0 }
  if (kind === 'notify') return { channel: 'inbox', message: '' }
  if (kind === 'subflow') return { workflow_id: '' }
  return {}
}

function selectOnly(key: string) {
  selection.value = [key]
}

function toggleSelect(key: string) {
  selection.value = selection.value.includes(key)
    ? selection.value.filter((item) => item !== key)
    : [...selection.value, key]
}

function removeSelected() {
  if (!selection.value.length) return
  remember()
  const keys = new Set(selection.value)
  nodes.value = nodes.value.filter((node) => !keys.has(node.key))
  edges.value = edges.value.filter((edge) => !keys.has(edge.from) && !keys.has(edge.to))
  selection.value = []
}

function copySelected() {
  clipboard.value = selected.value.map((node) => ({ ...node, config: { ...node.config } }))
}

function pasteClipboard() {
  if (!clipboard.value.length) return
  remember()
  const created = clipboard.value.map((node) => ({
    ...node,
    key: uid(node.kind),
    x: node.x + 24,
    y: node.y + 24,
    config: { ...node.config },
  }))
  nodes.value.push(...created)
  selection.value = created.map((node) => node.key)
}

function selectAll() {
  selection.value = nodes.value.map((node) => node.key)
}

function nudge(dx: number, dy: number) {
  if (!selection.value.length) return
  remember()
  for (const node of selected.value) {
    node.x = Math.max(0, node.x + dx)
    node.y = Math.max(0, node.y + dy)
  }
}

function snap(value: number, enabled: boolean): number {
  return enabled ? Math.round(value / GRID) * GRID : value
}

function canvasPoint(event: PointerEvent) {
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return { x: 0, y: 0 }
  return {
    x: (event.clientX - rect.left - tx.value) / scale.value,
    y: (event.clientY - rect.top - ty.value) / scale.value,
  }
}

function onBackgroundDown(event: PointerEvent) {
  if (event.button === 1 || spaceDown.value) {
    dragState.value = { mode: 'pan', startX: event.clientX, startY: event.clientY, origin: {} }
    return
  }
  const point = canvasPoint(event)
  if (!event.shiftKey) selection.value = []
  dragState.value = {
    mode: 'marquee',
    startX: point.x,
    startY: point.y,
    origin: {},
    marquee: { x: point.x, y: point.y, w: 0, h: 0 },
  }
  linkFrom.value = ''
}

function onNodeDown(event: PointerEvent, node: FlowNode) {
  event.stopPropagation()
  if (event.button === 1 || spaceDown.value) return
  if (event.shiftKey) toggleSelect(node.key)
  else if (!selection.value.includes(node.key)) selectOnly(node.key)
  const origin: Record<string, { x: number; y: number }> = {}
  for (const item of selected.value) origin[item.key] = { x: item.x, y: item.y }
  dragState.value = { mode: 'move', startX: event.clientX, startY: event.clientY, origin }
  remember()
}

function onPointerMove(event: PointerEvent) {
  pointer.value = canvasPoint(event)
  const state = dragState.value
  if (state.mode === 'pan') {
    tx.value += event.clientX - state.startX
    ty.value += event.clientY - state.startY
    state.startX = event.clientX
    state.startY = event.clientY
    return
  }
  if (state.mode === 'move') {
    const dx = (event.clientX - state.startX) / scale.value
    const dy = (event.clientY - state.startY) / scale.value
    const useSnap = !event.altKey
    for (const node of selected.value) {
      const base = state.origin[node.key]
      if (!base) continue
      node.x = Math.max(0, snap(base.x + dx, useSnap))
      node.y = Math.max(0, snap(base.y + dy, useSnap))
    }
    dirty.value = true
    return
  }
  if (state.mode === 'marquee' && state.marquee) {
    const point = canvasPoint(event)
    state.marquee = {
      x: Math.min(state.startX, point.x),
      y: Math.min(state.startY, point.y),
      w: Math.abs(point.x - state.startX),
      h: Math.abs(point.y - state.startY),
    }
  }
}

function onPointerUp() {
  const state = dragState.value
  if (state.mode === 'marquee' && state.marquee) {
    const box = state.marquee
    if (box.w > 4 || box.h > 4) {
      const hits = nodes.value
        .filter(
          (node) =>
            node.x < box.x + box.w &&
            node.x + NODE_W > box.x &&
            node.y < box.y + box.h &&
            node.y + NODE_H > box.y,
        )
        .map((node) => node.key)
      selection.value = Array.from(new Set([...selection.value, ...hits]))
    }
  }
  dragState.value = { mode: 'none', startX: 0, startY: 0, origin: {} }
}

function onWheel(event: WheelEvent) {
  event.preventDefault()
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return
  const mx = event.clientX - rect.left
  const my = event.clientY - rect.top
  const before = { x: (mx - tx.value) / scale.value, y: (my - ty.value) / scale.value }
  const next = Math.min(1.8, Math.max(0.4, scale.value * (event.deltaY < 0 ? 1.1 : 0.9)))
  scale.value = next
  tx.value = mx - before.x * next
  ty.value = my - before.y * next
}

function startLink(node: FlowNode) {
  linkFrom.value = node.key
  noticeText.value = '点击目标节点完成连线；Esc 取消'
}

function finishLink(node: FlowNode) {
  if (!linkFrom.value || linkFrom.value === node.key) return
  if (edges.value.some((edge) => edge.from === linkFrom.value && edge.to === node.key)) {
    noticeText.value = '这两个节点已经连过了'
    linkFrom.value = ''
    return
  }
  remember()
  edges.value.push({ from: linkFrom.value, to: node.key, condition: '' })
  linkFrom.value = ''
  noticeText.value = ''
}

function edgePath(edge: FlowEdge): string {
  const from = nodeByKey(edge.from)
  const to = nodeByKey(edge.to)
  if (!from || !to) return ''
  const x1 = from.x + NODE_W
  const y1 = from.y + NODE_H / 2
  const x2 = to.x
  const y2 = to.y + NODE_H / 2
  const mid = Math.max(30, Math.abs(x2 - x1) / 2)
  return `M ${x1} ${y1} C ${x1 + mid} ${y1}, ${x2 - mid} ${y2}, ${x2} ${y2}`
}

function validate(): string[] {
  const list: string[] = []
  if (!nodes.value.length) list.push('画布还是空的')
  if (!nodes.value.some((node) => node.kind === 'start')) list.push('缺少起点节点')
  if (!nodes.value.some((node) => node.kind === 'end')) list.push('缺少终点节点')
  for (const node of nodes.value) {
    if (node.kind === 'agent' && !String(node.config.instruction ?? '').trim()) {
      list.push(`「${node.label}」缺少指令`)
    }
    if (node.kind === 'condition' && !String(node.config.expression ?? '').trim()) {
      list.push(`「${node.label}」缺少条件表达式`)
    }
    if (node.kind === 'human' && !(node.config.assignees as string[] | undefined)?.length) {
      list.push(`「${node.label}」缺少处理人`)
    }
  }
  for (const edge of edges.value) {
    if (!nodeByKey(edge.from) || !nodeByKey(edge.to)) list.push('存在指向已删除节点的连线')
  }
  return list
}

async function loadWorkflows() {
  const { data } = await client.get<WorkflowItem[]>('/workflows')
  workflows.value = data
  if (!workflowId.value && data.length) workflowId.value = data[0].id
}

async function loadGraph() {
  if (!workflowId.value) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const { data } = await client.get<{ nodes: FlowNode[]; edges: FlowEdge[] }>(
      `/workflows/${workflowId.value}/graph`,
    )
    nodes.value = (data.nodes || []).map((node, index) => ({
      ...node,
      label: node.label || kindLabel(node.kind),
      config: node.config || {},
      x: Number(node.x ?? 80 + index * 40),
      y: Number(node.y ?? 80 + index * 40),
    }))
    edges.value = data.edges || []
    past.value = []
    future.value = []
    dirty.value = false
    problems.value = []
  } catch (error) {
    notify.error(apiError(error, '读取流程图失败'))
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!workflowId.value) return
  const issues = validate()
  problems.value = issues
  if (issues.length) {
    notify.error(`还有 ${issues.length} 处需要修正`)
    return
  }
  saving.value = true
  try {
    await client.put(`/workflows/${workflowId.value}/graph`, {
      nodes: nodes.value.map((node) => ({
        key: node.key,
        kind: node.kind,
        label: node.label,
        config: node.config,
        x: node.x,
        y: node.y,
      })),
      edges: edges.value,
    })
    dirty.value = false
    notify.ok('画布已保存')
  } catch (error) {
    notify.error(apiError(error, '保存失败'))
  } finally {
    saving.value = false
  }
}

async function createVersion() {
  if (!workflowId.value) return
  try {
    await save()
    const { data } = await client.post(`/workflows/${workflowId.value}/versions`, { note: '画布快照' })
    notify.ok(`已创建版本 v${data.version}`)
  } catch (error) {
    notify.error(apiError(error, '创建版本失败'))
  }
}

async function publish() {
  if (!workflowId.value) return
  try {
    const { data } = await client.post(`/workflows/${workflowId.value}/release`, {
      strategy: 'all',
      percent: 100,
      note: '从画布发布',
    })
    notify.ok(`已发布 v${data.version}`)
  } catch (error) {
    notify.error(apiError(error, '发布失败'))
  }
}

async function runNow() {
  if (!workflowId.value) return
  const issues = validate()
  problems.value = issues
  if (issues.length) return
  running.value = true
  try {
    await save()
    const { data } = await client.post(`/workflows/${workflowId.value}/run`, {
      input: '从画布发起的运行',
    })
    if (data?.state?.status === 'waiting_human') {
      notify.ok('已跑到人工任务，去「流程待办」处理后继续')
      router.push('/workflows/tasks')
    } else {
      notify.ok(`运行${data?.status === 'succeeded' ? '完成' : '结束'}：${data?.status ?? ''}`)
    }
  } catch (error) {
    notify.error(apiError(error, '运行失败'))
  } finally {
    running.value = false
  }
}

function onKeydown(event: KeyboardEvent) {
  const target = event.target as HTMLElement | null
  const typing = target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)
  if (event.code === 'Space' && !typing) {
    spaceDown.value = true
  }
  if (typing) return
  const mod = event.ctrlKey || event.metaKey
  const key = event.key.toLowerCase()
  if (mod && key === 'z' && event.shiftKey) {
    event.preventDefault()
    redo()
  } else if (mod && key === 'z') {
    event.preventDefault()
    undo()
  } else if (mod && key === 'y') {
    event.preventDefault()
    redo()
  } else if (mod && key === 'c') {
    event.preventDefault()
    copySelected()
  } else if (mod && key === 'v') {
    event.preventDefault()
    pasteClipboard()
  } else if (mod && key === 'a') {
    event.preventDefault()
    selectAll()
  } else if (mod && key === 's') {
    event.preventDefault()
    void save()
  } else if (mod && key === '0') {
    event.preventDefault()
    scale.value = 1
    tx.value = 40
    ty.value = 40
  } else if (key === 'delete' || key === 'backspace') {
    event.preventDefault()
    removeSelected()
  } else if (key === 'escape') {
    linkFrom.value = ''
    selection.value = []
  } else if (key === '+' || key === '=') {
    scale.value = Math.min(1.8, scale.value * 1.1)
  } else if (key === '-') {
    scale.value = Math.max(0.4, scale.value * 0.9)
  } else if (key.startsWith('arrow')) {
    event.preventDefault()
    const step = event.shiftKey ? 1 : GRID
    if (key === 'arrowleft') nudge(-step, 0)
    if (key === 'arrowright') nudge(step, 0)
    if (key === 'arrowup') nudge(0, -step)
    if (key === 'arrowdown') nudge(0, step)
  }
}

function onKeyup(event: KeyboardEvent) {
  if (event.code === 'Space') spaceDown.value = false
}

function onDoubleClick(event: MouseEvent) {
  const point = canvasPoint(event as unknown as PointerEvent)
  addNode('agent', { x: point.x, y: point.y })
}

function assigneesText(node: FlowNode): string {
  return ((node.config.assignees as string[] | undefined) ?? []).join('，')
}

function cfg(node: FlowNode, key: string): string {
  const value = node.config[key]
  return value === undefined || value === null ? '' : String(value)
}

function setCfg(node: FlowNode, key: string, value: string | number) {
  node.config[key] = value
  dirty.value = true
}

function setAssignees(node: FlowNode, value: string) {
  node.config.assignees = value
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  dirty.value = true
}

onMounted(async () => {
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('keyup', onKeyup)
  try {
    const { data } = await client.get<NodeDef[]>('/workflows/node-types')
    nodeDefs.value = data
  } catch {
    nodeDefs.value = []
  }
  await loadWorkflows()
  await loadGraph()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('keyup', onKeyup)
})
</script>

<template>
  <div class="view design">
    <div class="view-body design__body">
      <PageHeader
        kicker="DESIGN"
        title="流程设计"
        description="拖节点、连线、配条件；保存后可以直接发起运行，人工任务在「流程待办」处理。"
      >
        <template #actions>
          <LSelect
            v-model="workflowId"
            :options="workflows.map((item) => ({ value: item.id, label: item.name }))"
            placeholder="选择流程"
            class="pick"
            @update:model-value="loadGraph"
          />
          <LButton size="sm" variant="ghost" :loading="saving" @click="save">保存</LButton>
          <LButton size="sm" variant="outline" @click="createVersion">建版本</LButton>
          <LButton size="sm" variant="outline" @click="publish">发布</LButton>
          <LButton size="sm" variant="solid" :loading="running" @click="runNow">运行</LButton>
        </template>
      </PageHeader>

      <p v-if="noticeText" class="notice">{{ noticeText }}</p>
      <ul v-if="problems.length" class="problems" role="alert">
        <li v-for="item in problems" :key="item">{{ item }}</li>
      </ul>

      <!-- 画布内部错误仍走 problems 横幅；外层加载统一到四态的骨架 -->
      <LAsyncState v-if="loading" :loading="true" :rows="6" />

      <div v-else class="design__main">
        <aside class="palette" aria-label="节点类型">
          <p class="palette__title">节点</p>
          <button
            v-for="def in nodeDefs"
            :key="def.kind"
            type="button"
            class="palette__item"
            :title="`添加${def.label}`"
            @click="addNode(def.kind)"
          >{{ def.label }}</button>
          <p class="palette__hint">双击画布也能加一个智能体节点</p>
        </aside>

        <div
          ref="canvasRef"
          class="canvas"
          :class="{ 'is-panning': dragState.mode === 'pan' || spaceDown }"
          @pointerdown="onBackgroundDown"
          @pointermove="onPointerMove"
          @pointerup="onPointerUp"
          @pointerleave="onPointerUp"
          @wheel="onWheel"
          @dblclick="onDoubleClick"
        >
          <div
            class="canvas__stage"
            :style="{ transform: `translate(${tx}px, ${ty}px) scale(${scale})` }"
          >
            <svg class="links" width="4000" height="3000" aria-hidden="true">
              <path
                v-for="(edge, index) in edges"
                :key="`${edge.from}-${edge.to}-${index}`"
                :d="edgePath(edge)"
                class="link"
              />
            </svg>

            <div
              v-for="node in nodes"
              :key="node.key"
              class="node"
              :class="[`node--${node.kind}`, { 'is-selected': selection.includes(node.key) }]"
              :style="{ left: `${node.x}px`, top: `${node.y}px`, width: `${NODE_W}px`, height: `${NODE_H}px` }"
              @pointerdown="onNodeDown($event, node)"
              @pointerup.stop="linkFrom && finishLink(node)"
            >
              <span class="node__kind">{{ kindLabel(node.kind) }}</span>
              <span class="node__label">{{ node.label }}</span>
              <span
                v-if="node.kind !== 'end'"
                class="port port--out"
                title="从这里拉线到目标节点"
                @pointerdown.stop="startLink(node)"
              />
            </div>

            <div
              v-if="dragState.mode === 'marquee' && dragState.marquee"
              class="marquee"
              :style="{
                left: `${dragState.marquee.x}px`,
                top: `${dragState.marquee.y}px`,
                width: `${dragState.marquee.w}px`,
                height: `${dragState.marquee.h}px`,
              }"
            />
          </div>

          <div class="hud">
            <span>{{ Math.round(scale * 100) }}%</span>
            <span>{{ nodes.length }} 节点 · {{ edges.length }} 连线</span>
            <span v-if="dirty">未保存</span>
          </div>
        </div>

        <aside class="inspector" aria-label="节点属性">
          <LEmpty v-if="!single" compact title="选中一个节点" hint="点击节点后可改名称与配置。" />
          <template v-else>
            <p class="inspector__title">{{ kindLabel(single.kind) }}</p>
            <LField label="名称">
              <LInput v-model="single.label" @update:model-value="dirty = true" />
            </LField>
            <LField label="标识">
              <LInput :model-value="single.key" disabled mono />
            </LField>

            <template v-if="single.kind === 'agent'">
              <LField label="指令" hint="支持 {{变量}} 占位">
                <LTextarea
                  :model-value="cfg(single, 'instruction')"
                  :rows="4"
                  @update:model-value="setCfg(single, 'instruction', $event)"
                />
              </LField>
              <LField label="Agent">
                <LInput
                  :model-value="cfg(single, 'agent_key')"
                  @update:model-value="setCfg(single, 'agent_key', $event)"
                />
              </LField>
            </template>

            <template v-else-if="single.kind === 'condition'">
              <LField label="条件表达式" hint="例如 {{amount}} > 10000 或 contains({{input}}, '合同')">
                <LInput
                  :model-value="cfg(single, 'expression')"
                  mono
                  @update:model-value="setCfg(single, 'expression', $event)"
                />
              </LField>
              <p class="hint">连线上可写分支条件；不写条件的连线作为兜底分支。</p>
            </template>

            <template v-else-if="single.kind === 'human'">
              <LField label="任务标题">
                <LInput
                  :model-value="cfg(single, 'title')"
                  @update:model-value="setCfg(single, 'title', $event)"
                />
              </LField>
              <LField label="处理人" hint="逗号或空格分隔">
                <LInput
                  :model-value="assigneesText(single)"
                  placeholder="user_a, user_b"
                  @update:model-value="setAssignees(single, $event)"
                />
              </LField>
              <LField label="会签方式">
                <LSelect
                  :model-value="cfg(single, 'mode') || 'any'"
                  :options="[
                    { value: 'any', label: '或签（任一人）' },
                    { value: 'all', label: '会签（全部通过）' },
                    { value: 'sequential', label: '顺序会签' },
                  ]"
                  @update:model-value="setCfg(single, 'mode', $event)"
                />
              </LField>
            </template>

            <template v-else-if="single.kind === 'delay'">
              <LField label="等待秒数">
                <LInput
                  :model-value="cfg(single, 'seconds')"
                  mono
                  @update:model-value="setCfg(single, 'seconds', Number($event) || 0)"
                />
              </LField>
            </template>

            <template v-else-if="single.kind === 'notify'">
              <LField label="渠道">
                <LInput
                  :model-value="cfg(single, 'channel')"
                  @update:model-value="setCfg(single, 'channel', $event)"
                />
              </LField>
              <LField label="内容">
                <LTextarea
                  :model-value="cfg(single, 'message')"
                  :rows="3"
                  @update:model-value="setCfg(single, 'message', $event)"
                />
              </LField>
            </template>

            <template v-else-if="single.kind === 'subflow'">
              <LField label="子流程">
                <LSelect
                  :model-value="cfg(single, 'workflow_id')"
                  :options="workflows.map((item) => ({ value: item.id, label: item.name }))"
                  @update:model-value="setCfg(single, 'workflow_id', $event)"
                />
              </LField>
            </template>

            <div class="inspector__acts">
              <LButton size="sm" variant="plain" @click="removeSelected">删除节点</LButton>
            </div>
          </template>

          <div class="shortcuts">
            <p>Del 删除 · Ctrl+Z 撤销 · Ctrl+C/V 复制粘贴</p>
            <p>方向键微移 · 空格拖动画布 · 滚轮缩放</p>
            <p>从节点右侧圆点拉线到目标节点即可连线</p>
          </div>
        </aside>
      </div>
    </div>
  </div>
</template>

<style scoped>
.design__body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  height: 100%;
  min-height: 0;
}

.pick {
  min-width: 180px;
}

.notice {
  margin: 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.problems {
  margin: 0;
  padding: var(--sp-2) var(--sp-4);
  list-style: none;
  border-left: 2px solid var(--c-attention);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
  color: var(--c-text);
}

.design__main {
  display: grid;
  grid-template-columns: 148px minmax(0, 1fr) 272px;
  gap: var(--sp-3);
  flex: 1 1 auto;
  min-height: 0;
}

.palette,
.inspector {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  padding: var(--sp-3);
  overflow: auto;
}

.palette__title,
.inspector__title {
  margin: 0 0 var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  letter-spacing: 0.08em;
}

.palette__item {
  display: block;
  width: 100%;
  margin-bottom: 4px;
  padding: 6px 8px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  color: var(--c-text);
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}

.palette__item:hover {
  border-color: var(--c-accent);
}

.palette__item:active {
  background: var(--c-accent-wash);
}

.palette__hint {
  margin-top: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: 1.5;
}

.canvas {
  position: relative;
  overflow: hidden;
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background-color: var(--c-surface);
  background-image:
    linear-gradient(to right, var(--c-line) 1px, transparent 1px),
    linear-gradient(to bottom, var(--c-line) 1px, transparent 1px);
  background-size: 24px 24px;
  cursor: crosshair;
  touch-action: none;
}

.canvas.is-panning {
  cursor: grab;
}

.canvas__stage {
  position: absolute;
  inset: 0;
  transform-origin: 0 0;
}

.links {
  position: absolute;
  left: 0;
  top: 0;
  pointer-events: none;
}

.link {
  fill: none;
  stroke: var(--c-line-strong);
  stroke-width: 1.5;
}

.node {
  position: absolute;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  padding: 10px 14px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
  cursor: grab;
  user-select: none;
}

.node.is-selected {
  border-color: var(--c-accent);
  outline: 1px solid var(--c-accent);
  outline-offset: 1px;
}

.node--start,
.node--end {
  border-radius: 999px;
  justify-content: center;
  align-items: center;
}

.node--condition {
  border-style: dashed;
}

.node--human {
  border-left-width: 3px;
  border-left-color: var(--c-attention);
}

.node__kind {
  font-size: var(--fs-micro);
  letter-spacing: 0.1em;
  color: var(--c-text-mute);
}

.node__label {
  font-size: var(--fs-sm);
  color: var(--c-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.port {
  position: absolute;
  right: -6px;
  top: 50%;
  width: 11px;
  height: 11px;
  /* 用位移居中，不用 -5px 的负外边距：负边距会被间距网格判成不在刻度上，
     而且 11px 奇数高度下 -5px 只是四舍五入的近似 */
  transform: translateY(-50%);
  border: 1px solid var(--c-accent);
  border-radius: 50%;
  background: var(--c-surface);
  cursor: crosshair;
}

.port:hover {
  background: var(--c-accent);
}

.marquee {
  position: absolute;
  border: 1px solid var(--c-accent);
  background: var(--c-accent-wash);
  pointer-events: none;
}

.hud {
  position: absolute;
  right: 12px;
  bottom: 10px;
  display: flex;
  gap: 12px;
  padding: 4px 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.hint {
  margin: 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: 1.5;
}

.inspector__acts {
  margin-top: var(--sp-3);
  padding-top: var(--sp-3);
  border-top: 1px solid var(--c-line);
}

.shortcuts {
  margin-top: var(--sp-4);
  padding-top: var(--sp-3);
  border-top: 1px solid var(--c-line);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  line-height: 1.6;
}

.shortcuts p {
  margin: 0;
}

@media (max-width: 1100px) {
  .design__main {
    grid-template-columns: 120px minmax(0, 1fr);
  }

  .inspector {
    display: none;
  }
}
</style>
