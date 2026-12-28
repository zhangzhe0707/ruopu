<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LMenu from '@design/ui/LMenu.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LTable from '@design/ui/LTable.vue'
import { client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { money, num, when } from '@/lib/format'
import { statusLabel as sharedStatusLabel } from '@/lib/labels'
import { toast } from '@design'

interface TaskRow {
  id: string
  title: string
  status: string
  /** 后端给出的最后一轮回复状态：complete / failed / cancelled / pending… */
  last_reply_status?: string
  channel?: string
  message_count: number
  created_at: string
  updated_at: string
  usage?: {
    total_tokens: number
    cost: number
    currency: string
    priced: boolean
  }
}

interface TaskDetail {
  id: string
  messages?: { status?: string; role?: string }[]
}

type FilterKey = 'all' | 'active' | 'waiting' | 'done'

const router = useRouter()
const rows = ref<TaskRow[]>([])
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const filter = ref<FilterKey>('all')
const waitingIds = ref<Set<string>>(new Set())
/** 每个会话最后一轮的结果：任务进度看这一轮，会话 status 只表示「没被取消」。 */
const turnStates = ref<Record<string, string>>({})
const scanning = ref(false)

/** 按任务详情识别「等你确认」：消息状态为 awaiting_approval。 */
const SCAN_LIMIT = 20

const tabs: { key: FilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'active', label: '进行中' },
  { key: 'waiting', label: '等你确认' },
  { key: 'done', label: '已完成' },
]

const columns = [
  { key: 'title', title: '任务名与归属', grow: true },
  { key: 'status', title: '状态', width: '104px' },
  { key: 'source', title: '模型来源', width: '132px' },
  { key: 'span', title: '用时', width: '96px', align: 'right' as const },
  { key: 'cost', title: '费用', width: '72px', align: 'right' as const },
  { key: 'more', title: '更多', width: '56px', align: 'right' as const },
]

function rank(task: TaskRow): number {
  if (waitingIds.value.has(task.id)) return 0
  const state = derivedStatus(task)
  if (state === 'active') return 1
  if (state === 'cancelled' || state === 'failed') return 2
  return 3
}

const CLOSED_STATES = ['closed', 'cancelled', 'failed']

/**
 * 会话 status 只有 active/cancelled 两态、且创建后一直是 active，
 * 直接拿来当任务状态会让所有任务永远显示「进行中」。
 * 真实进度以最后一轮为准：complete → 已完成，failed/cancelled → 已中止，其余 → 进行中。
 */
function derivedStatus(task: TaskRow): string {
  const raw = turnStates.value[task.id] ?? task.last_reply_status ?? ''
  if (raw === 'complete' || raw === 'closed') return 'closed'
  if (raw === 'failed' || raw === 'cancelled') return raw
  if (raw === 'pending' || raw === 'running' || raw === 'awaiting_approval') return 'active'
  return task.status
}

const counts = computed(() => {
  const done = rows.value.filter((item) => CLOSED_STATES.includes(derivedStatus(item))).length
  return {
    all: rows.value.length,
    active: rows.value.filter((item) => derivedStatus(item) === 'active').length,
    waiting: waitingIds.value.size,
    done,
  }
})

const filtered = computed(() => {
  let list = rows.value
  if (filter.value === 'active') list = list.filter((item) => derivedStatus(item) === 'active')
  else if (filter.value === 'waiting') list = list.filter((item) => waitingIds.value.has(item.id))
  else if (filter.value === 'done') list = list.filter((item) => CLOSED_STATES.includes(derivedStatus(item)))
  return [...list]
    .sort((a, b) => rank(a) - rank(b) || String(b.updated_at).localeCompare(String(a.updated_at)))
    .map((item) => ({
      ...item,
      state: derivedStatus(item),
      code: item.id.slice(-6).toUpperCase(),
      source: sourceLabel(item.channel),
      span: spanText(item),
    }))
})

const emptyAll = computed(() => !loading.value && rows.value.length === 0)
const emptyFiltered = computed(() => !loading.value && rows.value.length > 0 && filtered.value.length === 0)

/** 状态词统一走 lib/labels，这里只补「还没有任何一轮」的空状态。 */
function statusLabel(status: string): string {
  return status ? sharedStatusLabel(status) : '未开始'
}

/** 状态徽标：完成绿、进行中蓝、中止灰，颜色只在语义处出现。 */
function statusTone(status: string): string {
  if (status === 'closed') return 'badge badge--ok'
  if (status === 'active') return 'badge badge--info'
  if (status === 'cancelled' || status === 'failed') return 'badge badge--warn'
  return 'badge'
}

/** 表格行里读状态：已在 filtered 里算好 state，回落到会话 status。 */
function rowState(row: unknown): string {
  const item = row as TaskRow & { state?: string }
  return item.state || item.status
}

function sourceLabel(channel?: string): string {
  if (!channel) return '—'
  if (channel === 'dsh') return 'DSH 内核'
  if (channel === 'tenant') return '自有模型'
  if (channel === 'platform') return '平台模型'
  if (channel === 'stub') return '备用通道'
  return channel
}

function spanText(task: TaskRow): string {
  const start = new Date(task.created_at).getTime()
  const end = new Date(task.updated_at).getTime()
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '—'
  const minutes = Math.max(0, Math.round((end - start) / 60000))
  if (minutes < 1) return '不到 1 分钟'
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} 小时`
  return `${Math.round(hours / 24)} 天`
}

/** 费用与聊天页同一口径：未产生用量显示占位符，未定价模型不伪装成 0 元。 */
function costText(task: TaskRow): string {
  const usage = task.usage
  if (!usage || !usage.total_tokens) return '—'
  if (!usage.priced) return '未定价'
  return money(usage.cost, usage.currency)
}

async function load() {
  loading.value = true
  errorText.value = ''
  unknownError.value = false
  try {
    const { data } = await client.get<TaskRow[]>('/chat/sessions')
    rows.value = Array.isArray(data) ? data : []
  } catch (error) {
    const flags = flagsFrom(error, '没能读取任务列表')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
  if (rows.value.length) void scanWaiting(Math.min(SCAN_LIMIT, rows.value.length))
}

/** 只读现有任务详情，按消息状态识别等待确认的任务；不新增接口。 */
async function scanWaiting(limit: number) {
  const candidates = rows.value.filter((item) => Number(item.message_count ?? 0) > 0).slice(0, limit)
  if (!candidates.length) return
  scanning.value = true
  const results = await Promise.allSettled(
    candidates.map((item) => client.get<TaskDetail>(`/chat/sessions/${item.id}`)),
  )
  const next = new Set<string>()
  const nextStates: Record<string, string> = {}
  for (const result of results) {
    if (result.status !== 'fulfilled') continue
    const detail = result.value.data
    const messages = detail.messages ?? []
    const waiting = messages.some((message) => message.status === 'awaiting_approval')
    if (waiting) next.add(detail.id)
    const lastReply = [...messages].reverse().find((message) => message.role === 'assistant')
    const state = lastReply?.status
    if (state) nextStates[detail.id] = state
  }
  waitingIds.value = next
  turnStates.value = { ...turnStates.value, ...nextStates }
  scanning.value = false
}

function openTask(row: Record<string, unknown>) {
  const id = String(row.id ?? '')
  if (id) void router.push(`/chat/${id}`)
}

function newTask() {
  void router.push('/chat')
}

function onMore(key: string, row: Record<string, unknown>) {
  const id = String(row.id ?? '')
  if (key === 'open' && id) {
    void router.push(`/chat/${id}`)
    return
  }
  if (key === 'copy' && id) {
    const code = id.slice(-6).toUpperCase()
    void navigator.clipboard?.writeText(code)
    toast(`已复制任务编号 ${code}`, 'neutral')
  }
}

const moreMenu = [
  { key: 'open', label: '打开任务' },
  { key: 'copy', label: '复制任务编号' },
]

watch(filter, (value) => {
  if (value === 'waiting') void scanWaiting(SCAN_LIMIT)
})

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="TASKS"
        title="任务"
        description="每一次交给 Agent 的事都在这里；点开任意一行查看结果与引用。"
      >
        <template #actions>
          <LButton variant="solid" @click="newTask">新建任务</LButton>
        </template>
      </PageHeader>

      <section class="readings" aria-label="任务读数">
        <div class="reading">
          <p class="reading__label">任务总数</p>
          <p class="reading__value">{{ num(counts.all) }}</p>
        </div>
        <div class="reading">
          <p class="reading__label">进行中</p>
          <p class="reading__value">{{ num(counts.active) }}</p>
        </div>
        <div class="reading">
          <p class="reading__label">等你确认</p>
          <p class="reading__value" :class="{ 'is-attention': counts.waiting > 0 }">{{ num(counts.waiting) }}</p>
        </div>
        <div class="reading">
          <p class="reading__label">已完成</p>
          <p class="reading__value">{{ num(counts.done) }}</p>
        </div>
      </section>

      <div class="toolbar">
        <!-- 筛同一份数据，不是切换面板：语义用 group + aria-pressed -->
        <div class="filters" role="group" aria-label="任务筛选">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            class="filter"
            :class="{ 'is-active': filter === tab.key }"
            :aria-pressed="filter === tab.key"
            @click="filter = tab.key"
          >
            {{ tab.label }}
            <span class="filter__count">{{ num(counts[tab.key]) }}</span>
          </button>
        </div>
        <span class="toolbar__hint">
          {{ scanning ? '正在核对等待确认…' : '列表只显示当前账号发起的任务' }}
        </span>
      </div>

      <LAsyncState
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :empty="emptyAll"
        :rows="6"
        empty-title="还没有任务"
        empty-hint="新建一个任务，或在对话里提出第一个问题——它会被自动记成任务。"
        context="任务列表"
        @retry="load"
        @refresh="load"
      >
        <template #empty-action>
          <LButton variant="solid" @click="newTask">新建任务</LButton>
        </template>

        <LEmpty
          v-if="emptyFiltered"
          :title="filter === 'waiting' ? '没有等你确认的任务' : '这个筛选下没有任务'"
          :hint="filter === 'waiting' ? '高风险调用需要确认时会出现在这里。' : '换个筛选，或新建一个任务。'"
        />

        <template v-else>
        <LTable :columns="columns" :rows="filtered" label="任务列表" @row-click="openTask">
          <template #cell-title="{ row }">
            <!--
              行点击只是鼠标的顺带便利；键盘与读屏用户需要一个真正的控件。
              任务名做成按钮后，Tab 能到达、回车能打开，读屏软件也会读成「链接/按钮」。
            -->
            <button type="button" class="task__open" @click.stop="openTask(row)">
              <span class="task__name">{{ (row as unknown as TaskRow).title || '未命名任务' }}</span>
            </button>
            <span class="task__sub">
              归属 我 · {{ num((row as unknown as TaskRow).message_count) }} 条消息 · {{ when((row as unknown as TaskRow).updated_at) }}
            </span>
          </template>
          <template #cell-status="{ row }">
            <span :class="statusTone(rowState(row))">{{ statusLabel(rowState(row)) }}</span>
          </template>
          <template #cell-source="{ row }">
            <span class="task__source">{{ sourceLabel((row as unknown as TaskRow).channel) }}</span>
          </template>
          <template #cell-cost="{ row }">
            <span class="is-mono" :title="costText(row as unknown as TaskRow)">{{ costText(row as unknown as TaskRow) }}</span>
          </template>
          <template #cell-more="{ row }">
            <span class="task__more" @click.stop>
              <LMenu :items="moreMenu" @select="(key) => onMore(key, row)">
                <template #trigger>
                  <button type="button" class="task__more-btn" :aria-label="`任务操作：${(row as unknown as TaskRow).title || '未命名任务'}`">⋯</button>
                </template>
              </LMenu>
            </span>
          </template>
        </LTable>

        <p class="footnote">
          「等你确认」按任务最近消息状态核对（本次检查最近 {{ Math.min(SCAN_LIMIT, counts.all) }} 个任务）；费用按任务用量与单价折算，未定价模型显示「未定价」。
        </p>
        </template>
      </LAsyncState>
    </div>
  </div>
</template>

<style scoped>
.readings {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--sp-4);
}

.reading {
  padding: var(--sp-4) var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.reading__label {
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
}

.reading__value {
  margin-top: 4px;
  font-family: var(--f-display);
  font-variant-numeric: tabular-nums;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: var(--ls-tight);
  line-height: 1.2;
  color: var(--c-text);
}

.reading__value.is-attention {
  color: var(--c-attention);
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-5);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
}

.filters {
  display: flex;
  gap: var(--sp-1);
}

.filter {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border-radius: var(--r-1);
  color: var(--c-text-mute);
  font-size: var(--fs-sm);
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
}

.filter:hover {
  color: var(--c-text);
  background: var(--c-surface-2);
}

.filter:active {
  background: var(--c-surface-3);
}

.filter.is-active {
  color: var(--c-text);
  font-weight: 600;
  background: var(--c-surface-3);
}

.filter__count {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.toolbar__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  white-space: nowrap;
}

.alert {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-warn-border);
  border-radius: var(--r-1);
  background: var(--c-warn-wash);
  color: var(--c-attention);
  font-size: var(--fs-sm);
}

.alert__retry {
  color: var(--c-attention);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.task__open {
  display: block;
  max-width: 100%;
  padding: 0;
  border: 0;
  background: none;
  text-align: left;
  cursor: pointer;
}

.task__open:hover .task__name {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.task__open:focus-visible {
  outline: 1px solid var(--c-signal);
  outline-offset: 2px;
}

.task__name {
  display: block;
  color: var(--c-text);
}

.task__sub {
  display: block;
  margin-top: 2px;
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.task__source {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.task__more {
  display: inline-flex;
  justify-content: flex-end;
}

.task__more-btn {
  width: 24px;
  height: 24px;
  color: var(--c-text-mute);
}

.task__more-btn:hover {
  color: var(--c-text);
}

.starter {
  padding: var(--sp-8) 0;
}

.starter__title {
  font-family: var(--f-display);
  font-size: var(--fs-title);
  font-weight: 600;
  color: var(--c-text);
}

.starter__hint {
  margin-top: var(--sp-2);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.starter__acts {
  margin-top: var(--sp-4);
}

.footnote {
  padding-top: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

@media (max-width: 900px) {
  .readings {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .reading:nth-child(3) {
    padding-left: 0;
    border-left: 0;
    border-top: 1px solid var(--c-line);
  }

  .reading:nth-child(4) {
    border-top: 1px solid var(--c-line);
  }
}

@media (max-width: 640px) {
  .toolbar {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
