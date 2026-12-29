<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import LCommandItem from '@design/ui/LCommandItem.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LSpinner from '@design/ui/LSpinner.vue'
import {
  buildCommands,
  defaultContext,
  rememberRecent,
  type ApprovalSummary,
  type CommandEntry,
  type DocumentSummary,
  type MemberSummary,
  type SessionSummary,
} from '@/commands/registry'
import { client } from '@/api/client'
import { useSession } from '@/stores/session'
import { t } from '@/lib/t'

const open = defineModel<boolean>('open', { default: false })

const router = useRouter()
const session = useSession()

const query = ref('')
const cursor = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
const loading = ref(false)
const sessions = ref<SessionSummary[]>([])
const documents = ref<DocumentSummary[]>([])
const members = ref<MemberSummary[]>([])
const approvals = ref<ApprovalSummary[]>([])
const modelName = ref('')
/** 资源组缓存 30s：连续开关面板不重复打四个接口 */
const RESOURCE_TTL = 30_000
let resourceLoadedAt = 0

/**
 * 七组：最近（任务 + 文档）、导航、动作是常驻；文档、成员、审批、模型是资源组，
 * 首字符输入后按需拉取。资源接口失败只隐藏该组，不弹错——命令面板是辅助入口，
 * 不能因为一个 403 就整体不可用。
 */
const GROUP_ORDER = ['recent', 'nav', 'action', 'document', 'member', 'approval', 'model'] as const
type PaletteGroup = (typeof GROUP_ORDER)[number]

const GROUP_MAP: Record<string, PaletteGroup> = {
  session: 'recent',
  document: 'document',
  nav: 'nav',
  action: 'action',
  member: 'member',
  approval: 'approval',
  model: 'model',
}

const GROUP_LABEL: Record<PaletteGroup, string> = {
  recent: t('palette.group.recent'),
  nav: t('palette.group.nav'),
  action: t('palette.group.action'),
  document: t('palette.group.document'),
  member: t('palette.group.member'),
  approval: t('palette.group.approval'),
  model: t('palette.group.model'),
}

/** 灯位语义：最近 = 有过活动（live），导航 = 可用（ok），动作 = 会改变状态（warn）。 */
const GROUP_LAMP: Record<PaletteGroup, 'ok' | 'warn' | 'live'> = {
  recent: 'live',
  nav: 'ok',
  action: 'warn',
  document: 'ok',
  member: 'ok',
  approval: 'warn',
  model: 'ok',
}

interface PaletteRow {
  entry: CommandEntry
  group: PaletteGroup
  lamp: 'ok' | 'warn' | 'live'
}

const commands = computed(() =>
  buildCommands(sessions.value, documents.value, {
    members: members.value,
    approvals: approvals.value,
    model: modelName.value,
  }),
)

const context = computed(() =>
  defaultContext({
    logout: () => {
      session.logout()
      void router.push('/login')
    },
    openSession: (sessionId: string, title: string) => {
      rememberRecent('session', sessionId, title)
      void router.push(`/chat/${sessionId}`)
    },
    openDocument: (documentId: string, title: string) => {
      rememberRecent('document', documentId, title)
      void router.push(`/knowledge?doc=${documentId}`)
    },
  }),
)

function score(entry: CommandEntry, needle: string): number {
  if (!needle) return 1
  const haystack = `${entry.label} ${entry.hint ?? ''} ${entry.keywords ?? ''} ${entry.group}`.toLowerCase()
  const value = needle.toLowerCase()
  if (haystack.includes(value)) return 3
  let index = 0
  for (const char of value) {
    index = haystack.indexOf(char, index)
    if (index < 0) return 0
    index += 1
  }
  return 1
}

function groupOf(entry: CommandEntry): PaletteGroup {
  // 会话并入「最近」；其余按真实归属成组
  return GROUP_MAP[entry.group] ?? 'action'
}

const rows = computed<PaletteRow[]>(() => {
  const needle = query.value.trim()
  return commands.value
    .map((entry) => ({ entry, rank: score(entry, needle), group: groupOf(entry) }))
    .filter((item) => item.rank > 0)
    .sort((a, b) => {
      const byGroup = GROUP_ORDER.indexOf(a.group) - GROUP_ORDER.indexOf(b.group)
      return byGroup !== 0 ? byGroup : b.rank - a.rank
    })
    .map((item) => ({ entry: item.entry, group: item.group, lamp: GROUP_LAMP[item.group] }))
})

watch(rows, () => {
  cursor.value = 0
})

async function loadDynamic() {
  if (!session.authed) {
    sessions.value = []
    documents.value = []
    return
  }
  loading.value = true
  try {
    const [sessionRes, documentRes] = await Promise.allSettled([
      client.get<SessionSummary[]>('/chat/sessions'),
      client.get<DocumentSummary[]>('/knowledge/documents'),
    ])
    if (sessionRes.status === 'fulfilled' && Array.isArray(sessionRes.value.data)) {
      sessions.value = sessionRes.value.data
    }
    if (documentRes.status === 'fulfilled' && Array.isArray(documentRes.value.data)) {
      documents.value = documentRes.value.data
    }
  } finally {
    loading.value = false
  }
}

/**
 * 资源组：打开面板时**不**发请求，用户输入第一个字符后才拉，结果缓存 30s。
 * 每次 Ctrl K 都打四个接口，在客户现场会把 1 秒能完成的事拖成 3 秒。
 * 失败静默：各自 catch 后置空，组自然消失。
 */
async function loadResources(keyword: string) {
  if (!session.authed || !keyword.trim()) return
  if (Date.now() - resourceLoadedAt < RESOURCE_TTL) return
  resourceLoadedAt = Date.now()
  const tasks: Promise<void>[] = [
    client
      .get<DocumentSummary[]>('/knowledge/documents')
      .then((res) => {
        if (Array.isArray(res.data)) documents.value = res.data
      })
      .catch(() => undefined),
  ]
  if (session.isAdmin) {
    tasks.push(
      client
        .get<MemberSummary[]>('/admin/members')
        .then((res) => {
          if (Array.isArray(res.data)) members.value = res.data
        })
        .catch(() => undefined),
      client
        .get<{ model?: string; channel?: { model?: string } }>('/admin/model-config')
        .then((res) => {
          modelName.value = res.data.model || res.data.channel?.model || ''
        })
        .catch(() => undefined),
    )
  } else {
    // 非 admin 不渲染成员与模型组，而不是渲染后报 403
    members.value = []
    modelName.value = ''
  }
  tasks.push(
    client
      .get<ApprovalSummary[]>('/approvals', { params: { status: 'pending' } })
      .then((res) => {
        if (Array.isArray(res.data)) approvals.value = res.data
      })
      .catch(() => undefined),
  )
  await Promise.all(tasks)
}

watch(open, async (value) => {
  if (!value) return
  query.value = ''
  cursor.value = 0
  await nextTick()
  inputRef.value?.focus()
  await loadDynamic()
})

watch(query, (value) => {
  if (value.trim()) void loadResources(value)
})

function close() {
  open.value = false
}

async function run(entry: CommandEntry) {
  close()
  await entry.run(context.value)
}

function move(delta: number) {
  const total = rows.value.length
  if (!total) return
  cursor.value = (cursor.value + delta + total) % total
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    move(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    move(-1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const row = rows.value[cursor.value]
    if (row) void run(row.entry)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    close()
  }
}

function onGlobalKey(event: KeyboardEvent) {
  const meta = event.metaKey || event.ctrlKey
  if (meta && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    open.value = !open.value
  }
}

onMounted(() => window.addEventListener('keydown', onGlobalKey))
onUnmounted(() => window.removeEventListener('keydown', onGlobalKey))
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="lpalette" role="dialog" aria-modal="true" aria-label="索引">
      <div class="lpalette__scrim" @click="close" />
      <div class="lpalette__card">
        <div class="lpalette__head">
          <LEtchLabel text="索引 / index" tone="signal" />
          <span class="lpalette__esc">ESC</span>
        </div>
        <div class="lpalette__input">
          <span class="lpalette__prompt" aria-hidden="true">›</span>
          <input
            ref="inputRef"
            v-model="query"
            class="lpalette__field"
            :placeholder="t('shell.palette.placeholder')"
            aria-label="命令输入"
            @keydown="onKeydown"
          />
          <LSpinner v-if="loading" :size="10" />
        </div>

        <div class="lpalette__list" role="listbox">
          <LEmpty
            v-if="rows.length === 0"
            compact
            title="没有匹配的条目"
            hint="换一个关键词，或按 Esc 关闭"
          />
          <div v-for="(row, index) in rows" :key="row.entry.key">
            <div v-if="index === 0 || rows[index - 1].group !== row.group" class="lpalette__group">
              <LEtchLabel :text="GROUP_LABEL[row.group]" />
            </div>
            <LCommandItem
              :label="row.entry.label"
              :hint="row.entry.hint"
              :shortcut="row.entry.group === 'nav' && row.entry.shortcut ? `g ${row.entry.shortcut}` : ''"
              :state="row.lamp"
              :active="index === cursor"
              @select="run(row.entry)"
              @mouseenter="cursor = index"
            />
          </div>
        </div>

        <footer class="lpalette__foot">
          <span class="lpalette__hint">↑↓ 选择 · ↵ 执行 · ESC 关闭</span>
          <span class="lpalette__count">
            {{ rows.length }} 项<template v-if="sessions.length || documents.length">
              · 任务 {{ sessions.length }} / 文档 {{ documents.length }}</template>
          </span>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.lpalette {
  position: fixed;
  inset: 0;
  z-index: var(--z-overlay);
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding-top: 54px;
}

.lpalette__scrim {
  position: absolute;
  inset: 0;
  background: var(--c-scrim);
}

.lpalette__card {
  position: relative;
  display: flex;
  flex-direction: column;
  width: min(var(--w-palette), calc(100vw - 48px));
  max-height: 68vh;
  border: 1px solid var(--c-groove-strong);
  border-radius: 0;
  background: var(--c-plate);
}

.lpalette__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 26px;
  padding: 0 var(--sp-5);
  border-bottom: 1px solid var(--c-groove);
  background: var(--c-plate-2);
}

.lpalette__esc {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: 0.1em;
  color: var(--c-muted);
}

.lpalette__input {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  height: var(--h-ctl-lg);
  padding: 0 var(--sp-5);
  border-bottom: 1px solid var(--c-groove);
}

.lpalette__prompt {
  font-family: var(--f-mono);
  font-size: var(--fs-title);
  line-height: 1;
  color: var(--c-signal);
}

.lpalette__field {
  flex: 1 1 auto;
  border: 0;
  outline: none;
  background: transparent;
  font-family: var(--f-body);
  font-size: var(--fs-body);
  color: var(--c-ink);
}

.lpalette__field::placeholder {
  color: var(--c-muted);
}

.lpalette__list {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: var(--sp-2) var(--sp-2) var(--sp-3);
}

.lpalette__group {
  padding: var(--sp-3) var(--sp-4) var(--sp-1);
}

.lpalette__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--sp-3) var(--sp-5) var(--sp-4);
  border-top: 1px solid var(--c-groove);
  background: var(--c-plate-2);
}

.lpalette__hint,
.lpalette__count {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: 0.08em;
  color: var(--c-muted);
}
</style>
