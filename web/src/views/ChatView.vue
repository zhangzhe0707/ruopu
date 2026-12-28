<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ChatDetails from '@/components/ChatDetails.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDrawer from '@design/ui/LDrawer.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LLamp from '@design/ui/LLamp.vue'
import LMenu from '@design/ui/LMenu.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LSpinner from '@design/ui/LSpinner.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LTag from '@design/ui/LTag.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { apiError, client, isUnknownOutcome } from '@/api/client'
import { clock, money, num, when } from '@/lib/format'
import { renderMarkdown } from '@/lib/markdown'
import { notify } from '@design/lib/toast'
import { rememberRecent } from '@/commands/registry'

interface Citation {
  title: string
  citation: string
  snippet: string
  document_id: string
  channel?: string
}

interface ToolEvent {
  key?: string
  status?: string
  approval_id?: string
  result?: unknown
  error?: string
}

interface Message {
  id: string
  seq: number
  role: 'user' | 'assistant' | 'tool' | 'system'
  content: string
  channel: string
  transport: string
  citations: Citation[]
  tool_events: ToolEvent[]
  status: string
  error: string
  created_at: string
}

interface SessionRow {
  id: string
  title: string
  status: string
  channel: string
  message_count: number
  updated_at: string
  usage?: SessionUsage
}

interface SessionUsage {
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  requests: number
  cost: number
  currency: string
  priced: boolean
  unpriced_models: string[]
}

interface SessionDetail extends SessionRow {
  messages: Message[]
}

interface TurnResponse {
  session_id: string
  turn_id?: string
  turn_status?: string
  channel?: string
  status: string
  usage?: SessionUsage
  messages: Message[]
  runtime_endpoint?: { source?: string; note?: string }
}

type LampState = 'ok' | 'warn' | 'fault' | 'live' | 'off'

/**
 * 回合状态机。界面只认这六个状态，避免各处自己判断。
 *
 * idle → submitting → running → settled
 *                  ↘ unknown（提交超时或断网，可能已被受理）
 * running ⇄ awaiting
 */
type Phase = 'idle' | 'submitting' | 'running' | 'awaiting' | 'settled' | 'unknown'

/** 单次发送的超时：必须大于后端 LLM_TIMEOUT_SECONDS（默认 120 秒）。 */
const SEND_TIMEOUT = 150_000
const POLL_MS = 1200
const DRAFT_PREFIX = 'ruopu.draft.'

const route = useRoute()
const router = useRouter()

const sessions = ref<SessionRow[]>([])
const messages = ref<Message[]>([])
const activeId = ref<string>('')
const activeTitle = ref('新任务')
const activeStatus = ref('active')
const input = ref('')
const useKnowledge = ref(true)
const topK = ref('3')
const loading = ref(false)
const loadingSessions = ref(false)
const errorText = ref('')
const noticeText = ref('')
const drawerOpen = ref(false)
const detailsOpen = ref(false)
const detailsCollapsed = ref(false)
const cancelOpen = ref(false)
const transcriptRef = ref<HTMLElement | null>(null)
const composerRef = ref<HTMLElement | null>(null)
const pendingApproval = ref<{ approvalId: string; skillKey: string } | null>(null)
const pendingRetry = ref<{ content: string } | null>(null)
const stashed = ref('')
const liveMessage = ref('')
const sessionUsage = ref<SessionUsage | null>(null)

const phase = ref<Phase>('idle')
const turnId = ref('')
const turnStartedAt = ref(0)
const elapsed = ref(0)
const baselineSeq = ref(0)
const unknownTicks = ref(0)
const endpointNote = ref('')

let pollTimer: number | null = null
let elapsedTimer: number | null = null

const topKOptions = [
  { label: '3 段', value: '3' },
  { label: '5 段', value: '5' },
  { label: '8 段', value: '8' },
]

const lastSeq = computed(() => (messages.value.length ? messages.value[messages.value.length - 1].seq : 0))
const empty = computed(() => !loading.value && messages.value.length === 0)
const busy = computed(
  () => phase.value === 'submitting' || phase.value === 'running' || phase.value === 'awaiting',
)

const runCode = computed(() => {
  if (turnId.value) return turnId.value.slice(-6).toUpperCase()
  if (activeId.value) return activeId.value.slice(-6).toUpperCase()
  return ''
})

/** 本次任务的 turn_id 只在提交成功后才有；刷新后只知道任务编号，不能把任务号冒充执行编号。 */
const runLabel = computed(() => '任务编号')

/** 任务费用：没有用量显示占位符；模型未定价如实说明，不把 0 当成免费。 */
const costLabel = computed(() => {
  const usage = sessionUsage.value
  if (!usage || !usage.total_tokens) return '—'
  if (!usage.priced) return '未定价'
  return money(usage.cost, usage.currency)
})

const tokensLabel = computed(() => {
  const usage = sessionUsage.value
  if (!usage || !usage.total_tokens) return ''
  return `${num(usage.total_tokens)} tokens`
})

const durationLabel = computed(() => {
  const seconds = elapsed.value
  if (!seconds) return ''
  const minutes = Math.floor(seconds / 60)
  return `${minutes}:${String(seconds % 60).padStart(2, '0')}`
})

const lastAssistant = computed<Message | null>(() => {
  for (let index = messages.value.length - 1; index >= 0; index -= 1) {
    if (messages.value[index].role === 'assistant') return messages.value[index]
  }
  return null
})

const phaseLabel = computed(() => {
  if (phase.value === 'unknown') return '结果未知'
  if (phase.value === 'awaiting') return '等你确认'
  if (phase.value === 'submitting') return '提交中'
  if (phase.value === 'running') return '进行中'
  if (lastAssistant.value) return statusLabel(lastAssistant.value.status)
  return '未开始'
})

/** 等你确认：历史消息里的待确认工具事件 + 本次刚触发的审批。 */
const approvalItems = computed(() => {
  const items = messages.value.flatMap((message) =>
    (message.tool_events || [])
      .filter((event) => event.status === 'pending_approval')
      .map((event) => ({
        key: `${message.id}-${event.approval_id ?? event.key ?? 'tool'}`,
        label: event.key || 'tool',
        approvalId: event.approval_id ?? '',
      })),
  )
  if (pendingApproval.value) {
    items.push({
      key: `pending-${pendingApproval.value.approvalId}`,
      label: pendingApproval.value.skillKey,
      approvalId: pendingApproval.value.approvalId,
    })
  }
  return items.filter((item) => item.approvalId)
})

/** 引用清单：取最近一条带引用的助手消息。 */
const latestCitations = computed<Citation[]>(() => {
  for (let index = messages.value.length - 1; index >= 0; index -= 1) {
    const item = messages.value[index]
    if (item.citations?.length) return item.citations
  }
  return []
})

const toolCount = computed(() =>
  messages.value.reduce((sum, item) => sum + (item.tool_events?.length || 0), 0),
)

const lastChannel = computed(() => {
  for (let index = messages.value.length - 1; index >= 0; index -= 1) {
    if (messages.value[index].channel) return messages.value[index].channel
  }
  return ''
})

const headMenu = computed(() => [
  { key: 'details', label: '本次任务' },
  { key: 'toggle-details', label: detailsCollapsed.value ? '显示详情栏' : '隐藏详情栏' },
  { key: 'sessions', label: '任务列表' },
  { key: 'new', label: '新建任务' },
  { key: 'sync', label: '同步一次', hint: '按 seq 补齐' },
  { key: 'copy-run', label: '复制任务编号' },
])

function channelState(channel: string): LampState {
  if (channel === 'dsh') return 'ok'
  if (channel === 'stub') return 'warn'
  if (channel === 'fallback') return 'live'
  return 'off'
}

function channelLabel(channel: string) {
  if (channel === 'dsh') return 'DSH 内核'
  if (channel === 'stub') return '备用通道'
  if (channel === 'fallback') return '备用回答'
  if (channel === 'runtime') return 'DSH 内核'
  return channel || '未知'
}

function roleLabel(role: string) {
  if (role === 'user') return '你'
  if (role === 'assistant') return 'Agent'
  if (role === 'tool') return '工具'
  return '系统'
}

function statusTone(status: string): 'ok' | 'warn' | 'danger' | 'neutral' {
  if (status === 'failed') return 'danger'
  if (status === 'cancelled') return 'warn'
  if (status === 'pending' || status === 'running') return 'neutral'
  return 'ok'
}

function statusLabel(status: string) {
  if (status === 'failed') return '失败'
  if (status === 'cancelled') return '已中止'
  if (status === 'pending') return '排队中'
  if (status === 'running') return '执行中'
  if (status === 'awaiting_approval') return '等你确认'
  return '完成'
}

/**
 * 引用条只显示一次文档名：服务端给的 `citation` 形如
 * 「资金支付与账期管理办法 · 第 1-3 段」，标题已经在前面单独显示过，
 * 原样渲染会读成两遍文档名。
 */
function citeRef(cite: Citation): string {
  const ref = String(cite.citation || '')
  if (cite.title && ref.startsWith(cite.title)) {
    return ref.slice(cite.title.length).replace(/^[\s·]+/, '')
  }
  return ref
}

function isDegraded(message: Message) {
  return message.role === 'assistant' && message.status === 'complete' && Boolean(message.error)
}

function isRetryable(message: Message) {
  return message.role === 'assistant' && (message.status === 'failed' || message.status === 'cancelled')
}

function isFailedTurn(message: Message) {
  return message.role === 'assistant' && (message.status === 'failed' || message.status === 'cancelled')
}

function failureReason(message: Message) {
  if (message.error) return message.error
  return message.status === 'cancelled' ? '本轮已中止，结果没有保存。' : '本轮执行失败，后端没有给出原因。'
}

function mergeMessages(incoming: Message[]) {
  const map = new Map(messages.value.map((item) => [item.id, item]))
  for (const item of incoming) map.set(item.id, item)
  messages.value = [...map.values()].sort((a, b) => a.seq - b.seq)
}

function nearBottom(): boolean {
  const node = transcriptRef.value
  if (!node) return true
  return node.scrollHeight - node.scrollTop - node.clientHeight < 160
}

async function scrollToEnd(force = false) {
  await nextTick()
  const node = transcriptRef.value
  if (node && (force || nearBottom())) node.scrollTop = node.scrollHeight
}

function focusComposer() {
  void nextTick(() => {
    const field = composerRef.value?.querySelector('textarea')
    if (field instanceof HTMLTextAreaElement) field.focus()
  })
}

/* ---------------- 草稿 ---------------- */

function draftKey(sessionId: string) {
  return `${DRAFT_PREFIX}${sessionId || 'new'}`
}

function saveDraft() {
  if (!input.value.trim()) return
  try {
    sessionStorage.setItem(draftKey(activeId.value), input.value)
  } catch {
    /* 存储不可用时不阻断输入 */
  }
}

function clearDraft(sessionId: string) {
  try {
    sessionStorage.removeItem(draftKey(sessionId))
  } catch {
    /* 同上 */
  }
}

function restoreDraft(sessionId: string) {
  try {
    const saved = sessionStorage.getItem(draftKey(sessionId))
    if (saved) input.value = saved
  } catch {
    /* 同上 */
  }
}

watch(input, () => {
  if (!input.value.trim()) {
    clearDraft(activeId.value)
    return
  }
  saveDraft()
})

/* ---------------- 轮询与终态 ---------------- */

function startPolling() {
  stopPolling()
  pollTimer = window.setInterval(() => {
    void pollOnce()
  }, POLL_MS)
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

function startTimer() {
  stopTimer()
  elapsedTimer = window.setInterval(() => {
    if (!turnStartedAt.value) return
    elapsed.value = Math.max(0, Math.round((Date.now() - turnStartedAt.value) / 1000))
  }, 1000)
}

function stopTimer() {
  if (elapsedTimer !== null) {
    window.clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

/** 本轮是否已经出现终态消息：assistant 的 complete / failed / cancelled / awaiting。 */
function detectOutcome(): 'settled' | 'awaiting' | null {
  for (let index = messages.value.length - 1; index >= 0; index -= 1) {
    const item = messages.value[index]
    if (item.seq <= baselineSeq.value) continue
    if (item.role !== 'assistant') continue
    if (item.status === 'awaiting_approval') return 'awaiting'
    if (item.status === 'complete' || item.status === 'failed' || item.status === 'cancelled') return 'settled'
    return null
  }
  return null
}

/** 后端已提交用户消息 → 说明这一轮被受理了，可以从「提交中」进入「进行中」。 */
function seesAcceptedTurn(): boolean {
  for (let index = messages.value.length - 1; index >= 0; index -= 1) {
    const item = messages.value[index]
    if (item.seq <= baselineSeq.value) continue
    if (item.role === 'user' && (item.status === 'pending' || item.status === 'running')) return true
  }
  return false
}

function settle(kind: 'settled' | 'awaiting') {
  phase.value = kind
  stopPolling()
  stopTimer()
  noticeText.value = ''
    liveMessage.value = kind === 'awaiting' ? '本次任务等待你确认' : `本次任务${phaseLabel.value}`
  void loadSessions()
}

async function pollOnce() {
  const added = await syncIncremental()
  const outcome = detectOutcome()
  if (outcome) {
    settle(outcome)
    return
  }
  if (phase.value === 'submitting' && seesAcceptedTurn()) {
    phase.value = 'running'
  }
  if (phase.value === 'unknown') {
    if (seesAcceptedTurn()) {
      phase.value = 'running'
      noticeText.value = ''
      return
    }
    if (!added) {
      unknownTicks.value += 1
      if (unknownTicks.value >= 3) noticeText.value = '未确认，请刷新查看'
    }
  }
}

/* ---------------- 加载 ---------------- */

async function loadSessions() {
  loadingSessions.value = true
  try {
    const { data } = await client.get<SessionRow[]>('/chat/sessions')
    sessions.value = data
    if (activeId.value) {
      const current = data.find((item) => item.id === activeId.value)
      if (current?.usage) sessionUsage.value = current.usage
    }
  } catch (err) {
    errorText.value = apiError(err, '任务列表加载失败')
  } finally {
    loadingSessions.value = false
  }
}

async function loadSession(sessionId: string) {
  loading.value = true
  try {
    const { data } = await client.get<SessionDetail>(`/chat/sessions/${sessionId}`)
    activeId.value = data.id
    activeTitle.value = data.title
    activeStatus.value = data.status
    sessionUsage.value = data.usage ?? null
    messages.value = [...data.messages].sort((a, b) => a.seq - b.seq)
    rememberRecent('session', data.id, data.title)
    restoreDraft(data.id)
    resumeIfUnfinished()
    hydrateDuration()
    await scrollToEnd(true)
    focusComposer()
  } catch (err) {
    errorText.value = apiError(err, '任务加载失败')
  } finally {
    loading.value = false
  }
}

/** 刷新或切回任务时：最后一条是未完成的用户消息 → 继续轮询，而不是假装它结束了。 */
function resumeIfUnfinished() {
  const last = messages.value[messages.value.length - 1]
  if (!last || last.role !== 'user') return
  if (last.status !== 'pending' && last.status !== 'running') return
  phase.value = 'running'
  baselineSeq.value = last.seq
  turnStartedAt.value = Date.parse(last.created_at) || Date.now()
  elapsed.value = Math.max(0, Math.round((Date.now() - turnStartedAt.value) / 1000))
  startTimer()
  startPolling()
}

/** 历史任务没有实时计时：用最后一条用户消息与它之后的助手消息估算本轮耗时。 */
function hydrateDuration() {
  const ordered = messages.value
  let userIndex = -1
  for (let index = ordered.length - 1; index >= 0; index -= 1) {
    if (ordered[index].role === 'user') {
      userIndex = index
      break
    }
  }
  if (userIndex < 0) {
    elapsed.value = 0
    return
  }
  const start = Date.parse(ordered[userIndex].created_at)
  const assistant = ordered.slice(userIndex + 1).find((item) => item.role === 'assistant')
  const end = assistant ? Date.parse(assistant.created_at) : Number.NaN
  elapsed.value =
    Number.isFinite(start) && Number.isFinite(end) && end >= start
      ? Math.round((end - start) / 1000)
      : 0
}

async function syncIncremental(): Promise<number> {
  if (!activeId.value) return 0
  const stick = nearBottom()
  try {
    const { data } = await client.get<Message[]>(`/chat/sessions/${activeId.value}/events`, {
      params: { after_seq: lastSeq.value },
    })
    if (!data.length) return 0
    mergeMessages(data)
    if (stick) await scrollToEnd(true)
    return data.length
  } catch {
    /* 单次补齐失败不打断输入，下一轮轮询或手动刷新会再试 */
    return 0
  }
}

async function createSession(): Promise<string | null> {
  try {
    const { data } = await client.post<SessionRow>('/chat/sessions', { title: '新对话', agent_key: 'default' })
    sessions.value = [data, ...sessions.value]
    activeId.value = data.id
    activeTitle.value = data.title
    activeStatus.value = data.status
    messages.value = []
    await router.replace(`/chat/${data.id}`)
    rememberRecent('session', data.id, data.title)
    return data.id
  } catch (err) {
    errorText.value = apiError(err, '创建任务失败')
    return null
  }
}

/** 「新建任务」只清空本地视图，首次发送时才真正落库。 */
function startNew() {
  saveDraft()
  stopPolling()
  stopTimer()
  phase.value = 'idle'
  turnId.value = ''
  turnStartedAt.value = 0
  elapsed.value = 0
  baselineSeq.value = 0
  messages.value = []
  activeId.value = ''
  activeTitle.value = '新对话'
  activeStatus.value = 'active'
  sessionUsage.value = null
  errorText.value = ''
  noticeText.value = ''
  pendingRetry.value = null
  stashed.value = ''
  restoreDraft('')
  void router.push('/chat')
  focusComposer()
}

/* ---------------- 发送与回合 ---------------- */

function onComposerKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey) return
  // 中文输入法选词时的回车不能触发发送：isComposing 与 keyCode 229 双保险
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void send()
}

async function send() {
  const text = input.value.trim()
  if (!text) return
  if (busy.value) {
    noticeText.value = '本轮还在执行，先等结果或中止本轮。'
    return
  }

  // 先占住状态再建任务：否则「新建任务 + 双击发送」会并发建出两个空任务
  phase.value = 'submitting'
  turnStartedAt.value = Date.now()
  elapsed.value = 0
  errorText.value = ''
  noticeText.value = ''
  pendingApproval.value = null
  pendingRetry.value = null

  let sessionId = activeId.value
  if (!sessionId) {
    sessionId = (await createSession()) ?? ''
    if (!sessionId) {
      phase.value = 'idle'
      stopTimer()
      return
    }
  }

  const draft = input.value
  clearDraft(sessionId)
  input.value = ''
  baselineSeq.value = lastSeq.value
  turnStartedAt.value = Date.now()
  unknownTicks.value = 0
  phase.value = 'submitting'
  startTimer()
  startPolling()

  try {
    const { data } = await client.post<TurnResponse>(
      `/chat/sessions/${sessionId}/messages`,
      { content: text, use_knowledge: useKnowledge.value, top_k: Number(topK.value) },
      { timeout: SEND_TIMEOUT },
    )
    if (data.turn_id) turnId.value = data.turn_id
    if (data.usage) sessionUsage.value = data.usage
    mergeMessages(data.messages ?? [])
    endpointNote.value = data.runtime_endpoint?.note ?? ''
    await loadSessions()
    if (data.status === 'awaiting_approval') {
      phase.value = 'awaiting'
      stopPolling()
      stopTimer()
      noticeText.value = '该回合触发了高风险工具，需要审批后继续。'
      notify.info('该回合触发了高风险工具，需要审批后继续')
    } else {
      settle('settled')
    }
  } catch (err) {
    if (isUnknownOutcome(err)) {
      // 超时或断网：后端可能已经受理。不报「失败」、不给重试，只核对。
      phase.value = 'unknown'
      noticeText.value = '结果未知，正在核对…'
      await syncIncremental()
    } else {
      phase.value = 'idle'
      stopPolling()
      stopTimer()
      errorText.value = `发送失败：${apiError(err, '发送失败')}`
      stashed.value = draft
      if (!input.value.trim()) {
        input.value = draft
        stashed.value = ''
        notify.info('内容已恢复')
      }
      await syncIncremental()
    }
  } finally {
    await scrollToEnd()
    focusComposer()
  }
}

function restoreStashed() {
  if (!stashed.value) return
  if (input.value.trim()) {
    pendingRetry.value = { content: stashed.value }
  } else {
    input.value = stashed.value
  }
  stashed.value = ''
  focusComposer()
}

async function confirmCancel() {
  cancelOpen.value = false
  if (!activeId.value) return
  try {
    const { data } = await client.post<{ cancelled: boolean; note: string }>(
      `/chat/sessions/${activeId.value}/cancel`,
    )
    notify.info(data.note || '已请求中止')
    await syncIncremental()
    if (detectOutcome() === 'settled') settle('settled')
  } catch (err) {
    notify.error(apiError(err, '中止失败'))
  }
}

/* ---------------- 重试与复制 ---------------- */

function retryMessage(message: Message) {
  if (busy.value) return
  const index = messages.value.findIndex((item) => item.id === message.id)
  if (index < 0) return
  for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
    const candidate = messages.value[cursor]
    if (candidate.role !== 'user' || !candidate.content) continue
    if (!input.value.trim()) {
      input.value = candidate.content
      notify.info('已填入上一次的提问')
      focusComposer()
      return
    }
    pendingRetry.value = { content: candidate.content }
    return
  }
  errorText.value = '找不到对应的用户消息，无法重新提问'
}

function applyRetry(mode: 'replace' | 'append') {
  const content = pendingRetry.value?.content ?? ''
  if (!content) return
  input.value = mode === 'replace' ? content : `${input.value.trim()}\n\n${content}`
  pendingRetry.value = null
  focusComposer()
}

async function copyText(text: string, hint: string) {
  try {
    await navigator.clipboard.writeText(text)
    notify.ok(hint)
  } catch {
    notify.error('复制失败，请手动选择文本')
  }
}

function copyMessage(message: Message) {
  void copyText(message.content || '', '已复制本条内容')
}

function quoteMessage(message: Message) {
  const lines = (message.content || '').split('\n').slice(0, 6)
  const quoted = lines.map((line) => `> ${line}`).join('\n')
  input.value = input.value.trim() ? `${quoted}\n\n${input.value}` : `${quoted}\n\n`
  focusComposer()
}

function copyDiagnostics(message: Message) {
  const payload = JSON.stringify(
    {
      session: activeId.value,
      turn: turnId.value,
      seq: message.seq,
      status: message.status,
      channel: message.channel,
      transport: message.transport,
      error: message.error,
      created_at: message.created_at,
    },
    null,
    2,
  )
  void copyText(payload, '诊断信息已复制')
}

function copyRunId() {
  if (!runCode.value) return
  void copyText(turnId.value || activeId.value, `${runLabel.value}已复制`)
}

/* ---------------- 审批与工具 ---------------- */

async function decide(approvalId: string, decision: 'approved' | 'rejected') {
  if (!activeId.value) return
  try {
    await client.post(`/chat/sessions/${activeId.value}/resume`, { approval_id: approvalId, decision })
    await syncIncremental()
    await loadSession(activeId.value)
    notify.ok(decision === 'approved' ? '已批准并继续' : '已拒绝')
  } catch (err) {
    notify.error(apiError(err, '审批提交失败'))
  }
}

async function invokeTool(key: string) {
  if (!activeId.value) return
  try {
    const { data } = await client.post<{ status: string; approval_id?: string }>(
      `/chat/sessions/${activeId.value}/tools`,
      { key, arguments: {} },
    )
    if (data.status === 'pending_approval' && data.approval_id) {
      pendingApproval.value = { approvalId: data.approval_id, skillKey: key }
      notify.info('该工具需要审批')
    }
    await syncIncremental()
  } catch (err) {
    notify.error(apiError(err, '工具调用失败'))
  }
}

/* ---------------- 导航与菜单 ---------------- */

function openSession(sessionId: string) {
  saveDraft()
  drawerOpen.value = false
  void router.push(`/chat/${sessionId}`)
}

function onHeadMenu(key: string) {
  if (key === 'details') detailsOpen.value = true
  else if (key === 'toggle-details') detailsCollapsed.value = !detailsCollapsed.value
  else if (key === 'sessions') drawerOpen.value = true
  else if (key === 'new') startNew()
  else if (key === 'sync') void syncIncremental()
  else if (key === 'copy-run') copyRunId()
}

watch(
  () => route.params.sessionId,
  (value) => {
    saveDraft()
    stopPolling()
    stopTimer()
    phase.value = 'idle'
    errorText.value = ''
    noticeText.value = ''
    elapsed.value = 0
    if (typeof value === 'string' && value) {
      if (value !== activeId.value) void loadSession(value)
      return
    }
    activeId.value = ''
    activeTitle.value = '新对话'
    messages.value = []
    restoreDraft('')
    focusComposer()
  },
)

onMounted(async () => {
  await loadSessions()
  const param = route.params.sessionId
  if (typeof param === 'string' && param) await loadSession(param)
  else restoreDraft('')
  await scrollToEnd(true)
})

onBeforeUnmount(() => {
  saveDraft()
  stopPolling()
  stopTimer()
})
</script>

<template>
  <div class="view record">
    <div class="view-body view-body--wide record__body">
      <header class="chat-head">
        <div class="chat-head__id">
          <LEtchLabel text="任务 · task" tone="signal" />
          <h1 class="chat-head__title">{{ activeTitle }}</h1>
          <p class="meta">
            任务编号 #{{ runCode || '—' }} · {{ phaseLabel }} · 用时 {{ durationLabel || '—' }} · 费用 {{ costLabel }}
          </p>
        </div>

        <div class="chat-head__right">
          <span v-if="phase === 'unknown'" class="chat-state chat-state--warn">结果未知</span>
          <span v-else-if="busy" class="chat-state">
            <LLamp state="live" pulse />
            进行中 {{ durationLabel }}
          </span>
          <span v-else class="chat-state chat-state--quiet">{{ phaseLabel }}</span>

          <button
            v-if="runCode"
            type="button"
            class="run-code"
            :title="`复制${runLabel} ${runCode}`"
            @click="copyRunId"
          >
            #{{ runCode }}
          </button>

          <LButton v-if="busy" size="sm" variant="danger" @click="cancelOpen = true">中止本轮</LButton>

          <LMenu :items="headMenu" @select="onHeadMenu">
            <template #trigger>
              <!-- 真按钮：span + role="button" 不带 tabindex 时键盘用户根本到不了 -->
              <button type="button" class="head-more" aria-label="更多操作">⋯</button>
            </template>
          </LMenu>
        </div>
      </header>

      <p v-if="errorText" class="alert" role="alert">
        {{ errorText }}
        <button type="button" class="alert__close" aria-label="关闭提示" @click="errorText = ''">✕</button>
      </p>

      <section v-if="approvalItems.length" class="approval-strip" aria-label="等你确认的调用">
        <span class="approval-strip__icon"><LLamp state="warn" pulse /></span>
        <span class="approval-strip__text">{{ approvalItems.length }} 项高风险调用等待处理</span>
        <span class="approval-strip__acts">
          <LButton
            v-if="approvalItems.length === 1 && approvalItems[0].approvalId"
            size="sm"
            variant="solid"
            @click="decide(approvalItems[0].approvalId, 'approved')"
          >
            批准
          </LButton>
          <LButton
            v-if="approvalItems.length === 1 && approvalItems[0].approvalId"
            size="sm"
            variant="danger"
            @click="decide(approvalItems[0].approvalId, 'rejected')"
          >
            拒绝
          </LButton>
          <LButton size="sm" variant="plain" @click="router.push('/approvals')">查看全部</LButton>
        </span>
      </section>

      <p class="sr-only" aria-live="assertive">{{ liveMessage }}</p>

      <section class="chat-grid" :class="{ 'is-details-hidden': detailsCollapsed }">
        <div class="center">
          <div
            ref="transcriptRef"
            class="transcript"
            role="log"
            aria-live="polite"
            aria-relevant="additions"
            :aria-busy="busy"
          >
            <div class="transcript__inner">
              <div v-if="empty && !errorText" class="chat-empty">
                <p class="chat-empty__lead">直接输入即可，发送后会创建任务。</p>
                <p class="chat-empty__hint">开启知识库检索后，回答会附带可核对的引用。</p>
              </div>
              <LSpinner v-else-if="loading" label="读取任务…" />

              <article
                v-for="message in messages"
                :key="message.id"
                class="msg"
                :class="`msg--${message.role}`"
              >
                <header class="msg__meta">
                  <span class="msg__role">{{ roleLabel(message.role) }}</span>
                  <span class="msg__time">{{ clock(message.created_at) }}</span>
                  <LTag
                    v-if="message.role === 'assistant' && isFailedTurn(message)"
                    :tone="statusTone(message.status)"
                    dense
                    mono
                  >
                    {{ statusLabel(message.status) }}
                  </LTag>
                  <LTag v-else-if="isDegraded(message)" tone="warn" dense mono :title="message.error">备用回答</LTag>
                  <span v-if="message.channel" class="msg__chan" :title="channelLabel(message.channel)">
                    <LLamp :state="channelState(message.channel)" />
                    {{ channelLabel(message.channel) }}
                  </span>
                  <div class="msg__actions">
                    <button type="button" class="msg__act" @click="copyMessage(message)">复制</button>
                    <button
                      v-if="message.role === 'assistant'"
                      type="button"
                      class="msg__act"
                      @click="quoteMessage(message)"
                    >
                      引用
                    </button>
                  </div>
                </header>

                <div v-if="message.role === 'assistant'" class="msg__body">
                  <div v-if="message.content" class="msg__md" v-html="renderMarkdown(message.content)" />
                  <p v-else-if="message.status === 'awaiting_approval'" class="msg__text msg__text--muted">
                    等你确认后继续。
                  </p>

                  <div v-if="isFailedTurn(message)" class="failure">
                    <p class="failure__reason">{{ failureReason(message) }}</p>
                    <div class="failure__acts">
                      <LButton size="sm" variant="solid" :disabled="busy" @click="retryMessage(message)">
                        重新提问（新增一轮）
                      </LButton>
                      <LButton size="sm" variant="plain" @click="copyDiagnostics(message)">
                        复制诊断信息
                      </LButton>
                    </div>
                  </div>
                  <p v-else-if="isDegraded(message)" class="msg__note">{{ message.error }}</p>
                  <p v-else-if="message.error" class="msg__error">{{ message.error }}</p>

                  <ul v-if="message.citations?.length" class="cite">
                    <li v-for="(cite, index) in message.citations" :key="`${message.id}-${index}`" class="cite__item">
                      <span class="cite__title">{{ cite.title }}</span>
                      <span class="cite__ref">{{ citeRef(cite) }}</span>
                    </li>
                  </ul>

                  <details v-if="message.tool_events?.length" class="tools">
                    <summary class="tools__summary">工具事件 {{ message.tool_events.length }} 次</summary>
                    <div
                      v-for="(event, index) in message.tool_events"
                      :key="`${message.id}-tool-${index}`"
                      class="tools__row"
                    >
                      <LLamp :state="event.status === 'pending_approval' ? 'warn' : 'off'" />
                      <span class="tools__key">{{ event.key || 'tool' }}</span>
                      <span class="tools__state">{{ event.status || 'unknown' }}</span>
                    </div>
                  </details>

                </div>

                <div v-else class="msg__body">
                  <p class="msg__text">{{ message.content }}</p>
                </div>
              </article>

              <div v-if="busy" class="turn-live">
                <LLamp state="live" pulse />
                <span class="turn-live__text">
                  {{ phase === 'submitting' ? '已提交，等待受理…' : phase === 'awaiting' ? '等你确认后继续' : '本次任务执行中' }}
                </span>
                <span class="turn-live__time">{{ durationLabel }}</span>
              </div>
            </div>
          </div>

          <footer class="composer">
            <div class="composer__inner">
              <div v-if="pendingRetry" class="draft-bar">
                <span class="draft-bar__text">待发送：上一次的提问</span>
                <span class="draft-bar__acts">
                  <LButton size="sm" variant="plain" @click="applyRetry('replace')">替换</LButton>
                  <LButton size="sm" variant="plain" @click="applyRetry('append')">追加</LButton>
                  <LButton size="sm" variant="ghost" @click="pendingRetry = null">取消</LButton>
                </span>
              </div>

              <div v-if="stashed" class="draft-bar">
                <span class="draft-bar__text">上次未发出的内容已暂存</span>
                <LButton size="sm" variant="plain" @click="restoreStashed">恢复内容</LButton>
              </div>

              <div class="composer__opts">
                <LSwitch v-model="useKnowledge" label="检索知识库" />
                <span class="composer__label">段数</span>
                <LSegmented v-model="topK" :options="topKOptions" size="sm" mode="filter" label="检索段落数" />
                <span class="composer__tip">Enter 发送 · Shift+Enter 换行</span>
              </div>

              <div class="composer__row">
                <div ref="composerRef" class="composer__field">
                  <LTextarea
                    v-model="input"
                    :rows="3"
                    aria-label="任务输入"
                    placeholder="描述任务，或提问。支持在回复中标注引用来源。"
                    @keydown="onComposerKeydown"
                  />
                </div>
                <div class="composer__side">
                  <LButton
                    :variant="input.trim() && !busy ? 'solid' : 'outline'"
                    :loading="phase === 'submitting'"
                    :disabled="!input.trim() || busy"
                    @click="send"
                  >
                    {{ busy ? '执行中' : '发送' }}
                  </LButton>
                  <LButton v-if="busy" variant="ghost" size="sm" @click="cancelOpen = true">中止本轮</LButton>
                </div>
              </div>

              <p v-if="noticeText" class="composer__notice" role="status">{{ noticeText }}</p>
            </div>
          </footer>
        </div>

        <aside class="details" aria-label="本次任务">
          <ChatDetails
            :run-id="runCode"
            :run-label="runLabel"
            :session-code="activeId ? activeId.slice(-6).toUpperCase() : '—'"
            :channel="lastChannel ? channelLabel(lastChannel) : ''"
            :duration="durationLabel"
            :cost="costLabel"
            :tokens="tokensLabel"
            :phase-label="phaseLabel"
            :citations="latestCitations"
            :tool-count="toolCount"
            :pending-count="approvalItems.length"
            :endpoint-note="endpointNote"
            @copy-run="copyRunId"
            @sync="syncIncremental"
            @invoke-tool="invokeTool('sandbox.run')"
          />
        </aside>
      </section>
    </div>

    <LDrawer v-model="drawerOpen" title="任务" description="选择要回看的任务">
      <LAsyncState v-if="loadingSessions" :loading="true" :rows="4" />
      <LEmpty
        v-else-if="sessions.filter((item) => item.message_count > 0).length === 0"
        compact
        title="还没有任务"
        hint="发送第一条消息后会自动创建。"
      />
      <ul v-else class="slist">
        <li v-for="item in sessions.filter((row) => row.message_count > 0)" :key="item.id">
          <button
            type="button"
            class="slist__row"
            :class="{ 'is-active': item.id === activeId }"
            @click="openSession(item.id)"
          >
            <span class="slist__title">{{ item.title }}</span>
            <span class="slist__meta">{{ item.message_count }} 条 · {{ when(item.updated_at) }}</span>
          </button>
        </li>
      </ul>
    </LDrawer>

    <LDrawer v-model="detailsOpen" title="本次任务" description="过程记录与引用">
      <ChatDetails
        :run-id="runCode"
        :run-label="runLabel"
        :session-code="activeId ? activeId.slice(-6).toUpperCase() : '—'"
        :channel="lastChannel ? channelLabel(lastChannel) : ''"
        :duration="durationLabel"
        :cost="costLabel"
        :tokens="tokensLabel"
        :phase-label="phaseLabel"
        :citations="latestCitations"
        :tool-count="toolCount"
        :pending-count="approvalItems.length"
        :endpoint-note="endpointNote"
        @copy-run="copyRunId"
        @sync="syncIncremental"
        @invoke-tool="invokeTool('sandbox.run')"
      />
    </LDrawer>

    <LDialog
      v-model="cancelOpen"
      title="中止本轮"
      description="中止只表示本轮结果不再追加：已产生的用量仍会计费，当前结果不会保存。"
      :width="420"
    >
      <p class="cancel-note">如果只是想换话题，可以等本轮结束；中止后用「重新提问」再发起一轮。</p>
      <template #footer>
        <LButton variant="ghost" @click="cancelOpen = false">继续等待</LButton>
        <LButton variant="danger" @click="confirmCancel">确认中止</LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
/* 对话页锁在视口内：只有转录区滚动，头部与 composer 常驻 */
.record {
  height: 100%;
  min-height: 0;
}

.record__body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  height: 100%;
  min-height: 0;
}

/* ---------- 头部 ---------- */
.chat-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-5);
  flex-wrap: wrap;
  padding-bottom: 0;
  border-bottom: 0;
}

.chat-head__id {
  min-width: 0;
}

.chat-head__title {
  margin: 4px 0 2px;
  font-family: var(--f-display);
  font-size: 24px;
  font-weight: 700;
  line-height: var(--lh-tight);
  letter-spacing: var(--ls-display);
  color: var(--c-text);
}

.chat-head__right {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.chat-state {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-pill);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-dim);
}

.chat-state--warn {
  border-color: var(--c-warn-border);
  background: var(--c-warn-wash);
  color: var(--c-warn);
}

.chat-state--quiet {
  color: var(--c-text-mute);
}

.run-code {
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-pill);
  background: var(--c-surface-2);
  color: var(--c-text-mute);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
}

.run-code:hover {
  border-color: var(--c-accent);
  color: var(--c-accent);
}

.run-code:active {
  background: var(--c-accent-wash);
}

.head-more {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 34px;
  height: var(--h-ctl-sm);
  padding: 0;
  background: none;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  color: var(--c-text-dim);
  font-size: inherit;
  cursor: pointer;
}

.head-more:hover {
  border-color: var(--c-accent);
  color: var(--c-text);
}

/* ---------- 提示 ---------- */
.alert {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  color: var(--c-fault);
  font-size: var(--fs-meta);
}

.alert__close {
  flex: none;
  color: var(--c-fault);
  font-size: var(--fs-meta);
}

/* ---------- 等你确认条：任何宽度都可见 ---------- */
.approval-strip {
  position: sticky;
  top: 0;
  z-index: 5;
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-warn-border);
  border-radius: var(--r-1);
  background: var(--c-warn-wash);
  flex-wrap: wrap;
}

.approval-strip__icon {
  display: inline-flex;
}

.approval-strip__text {
  flex: 1 1 auto;
  font-size: var(--fs-sm);
  color: var(--c-warn);
}

.approval-strip__acts {
  display: flex;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

/* ---------- 两栏 ---------- */
.chat-grid {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 292px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
  overflow: hidden;
}

.center {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

.transcript {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: var(--sp-6) var(--sp-7) var(--sp-3);
}

.transcript__inner {
  max-width: 760px;
  margin: 0 auto;
}

/* ---------- 空态 ---------- */
.chat-empty {
  padding: var(--sp-9) 0 var(--sp-6);
  text-align: center;
}

.chat-empty__lead {
  margin: 0;
  font-size: var(--fs-lead);
  color: var(--c-text);
}

.chat-empty__hint {
  margin: var(--sp-3) 0 0;
  font-size: var(--fs-sm);
  color: var(--c-text-mute);
}

/* ---------- 消息 ---------- */
.msg {
  width: 100%;
  margin-inline: auto;
  padding: var(--sp-5) 0 var(--sp-5);
  border-bottom: 1px solid var(--c-line);
}

.msg:last-of-type {
  border-bottom: 0;
}

.msg--user .msg__body {
  padding: var(--sp-4) var(--sp-5);
  border: 1px solid var(--c-line);
  border-left: 3px solid var(--c-accent-dim);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.msg__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-3);
  margin-bottom: 10px;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.msg__role {
  color: var(--c-text-dim);
  font-weight: 500;
}

.msg__chan {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
}

.msg__body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  min-width: 0;
}

.msg__text {
  margin: 0;
  font-family: var(--f-body);
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: var(--c-text);
  white-space: pre-wrap;
  word-break: break-word;
}

.msg__text--muted {
  color: var(--c-text-mute);
}

.msg__note {
  margin: 0;
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid var(--c-warn);
  background: var(--c-warn-wash);
  font-size: var(--fs-micro);
  line-height: var(--lh-snug);
  color: var(--c-warn);
}

.msg__error {
  margin: 0;
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-fault);
}

/* ---------- Markdown ---------- */
.msg__md {
  font-family: var(--f-body);
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: var(--c-text);
  overflow-wrap: anywhere;
}

.msg__md :deep(p) {
  margin: 0 0 var(--sp-3);
}

.msg__md :deep(p:last-child) {
  margin-bottom: 0;
}

.msg__md :deep(h1),
.msg__md :deep(h2),
.msg__md :deep(h3),
.msg__md :deep(h4) {
  margin: var(--sp-4) 0 var(--sp-2);
  font-size: var(--fs-lead);
  font-weight: 600;
  line-height: var(--lh-tight);
}

.msg__md :deep(h1:first-child),
.msg__md :deep(h2:first-child),
.msg__md :deep(h3:first-child) {
  margin-top: 0;
}

.msg__md :deep(ul),
.msg__md :deep(ol) {
  margin: 0 0 var(--sp-3);
  padding-left: var(--sp-6);
}

.msg__md :deep(ul) {
  list-style: disc;
}

.msg__md :deep(ol) {
  list-style: decimal;
}

.msg__md :deep(li) {
  margin: var(--sp-1) 0;
}

.msg__md :deep(blockquote) {
  margin: 0 0 var(--sp-3);
  padding: var(--sp-2) var(--sp-4);
  border-left: 2px solid var(--c-accent);
  background: var(--c-surface-2);
  color: var(--c-text-dim);
}

.msg__md :deep(code) {
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--c-surface-3);
  font-family: var(--f-mono);
  font-size: 0.92em;
}

.msg__md :deep(pre) {
  margin: 0 0 var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-sunken);
  overflow-x: auto;
}

.msg__md :deep(pre code) {
  padding: 0;
  background: transparent;
  font-size: var(--fs-sm);
}

.msg__md :deep(table) {
  width: 100%;
  margin: 0 0 var(--sp-3);
  border-collapse: collapse;
  font-size: var(--fs-sm);
}

.msg__md :deep(th),
.msg__md :deep(td) {
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--c-line);
  text-align: left;
}

.msg__md :deep(th) {
  background: var(--c-surface-2);
  color: var(--c-text-dim);
}

.msg__md :deep(a) {
  color: var(--c-accent);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.msg__md :deep(hr) {
  border: 0;
  border-top: 1px solid var(--c-line);
  margin: var(--sp-4) 0;
}

/* ---------- 失败块 ---------- */
.failure {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
}

.failure__reason {
  margin: 0;
  font-size: var(--fs-sm);
  line-height: var(--lh-snug);
  color: var(--c-fault);
}

.failure__acts {
  display: flex;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

/* ---------- 引用与工具 ---------- */
.cite {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-3);
  margin: 0;
  padding: 0;
  list-style: none;
}

.cite__item {
  display: inline-flex;
  align-items: baseline;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--c-line);
  border-left: 2px solid var(--c-accent);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.cite__title {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.cite__ref {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.tools {
  border-top: 1px dashed var(--c-line);
  padding-top: var(--sp-2);
}

.tools__summary {
  cursor: pointer;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: var(--ls-meta);
  color: var(--c-text-mute);
}

.tools__row {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-top: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.tools__key {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.tools__state {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: var(--ls-meta);
  color: var(--c-text-mute);
}

/* ---------- 消息操作：放在元信息行右侧，悬停或聚焦出现，不额外占竖向空间 ---------- */
.msg__actions {
  display: flex;
  gap: var(--sp-3);
  margin-left: auto;
  opacity: 0;
  transition: opacity var(--dur-fast) var(--ease);
}

.msg:hover .msg__actions,
.msg:focus-within .msg__actions {
  opacity: 1;
}

.msg__act {
  padding: 0 var(--sp-2);
  color: var(--c-text-mute);
  font-size: var(--fs-micro);
}

.msg__act:hover,
.msg__act:focus-visible {
  color: var(--c-accent);
}

@media (hover: none) {
  .msg__actions {
    opacity: 1;
  }
}

/* ---------- 运行中占位 ---------- */
.turn-live {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-4) 0 var(--sp-5);
  color: var(--c-text-dim);
}

.turn-live__text {
  font-size: var(--fs-sm);
}

.turn-live__time {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

/* ---------- composer ---------- */
.composer {
  flex: none;
  padding: var(--sp-3) var(--sp-7) var(--sp-4);
  border-top: 1px solid var(--c-line);
  background: var(--c-surface);
}

.composer__inner {
  max-width: 760px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.composer__opts {
  display: flex;
  align-items: center;
  gap: var(--sp-5);
  flex-wrap: wrap;
}

.composer__label {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.composer__tip {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.composer__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 128px;
  gap: var(--sp-3);
  align-items: stretch;
}

.composer__field {
  min-width: 0;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
  overflow: hidden;
  transition: border-color var(--dur-fast) var(--ease), box-shadow var(--dur-fast) var(--ease);
}

.composer__field:focus-within {
  border-color: var(--c-accent-dim);
  box-shadow: 0 0 0 2px var(--c-accent-wash);
}

/* 输入框自己不再画边框：焦点由外层容器统一表达，避免双层描边 */
.composer__field :deep(.ltextarea) {
  border: 0;
  border-radius: 0;
  box-shadow: none;
  background: transparent;
}

.composer__field :deep(.ltextarea:focus) {
  box-shadow: none;
}

.composer__side {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.composer__notice {
  margin: 0;
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.draft-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  flex-wrap: wrap;
}

.draft-bar__text {
  font-size: var(--fs-micro);
  color: var(--c-text-dim);
}

.draft-bar__acts {
  display: flex;
  gap: var(--sp-2);
}

/* ---------- 详情栏 ---------- */
.details {
  border-left: 1px solid var(--c-line);
  background: var(--c-surface);
  overflow: auto;
}

.chat-grid.is-details-hidden {
  grid-template-columns: minmax(0, 1fr);
}

.chat-grid.is-details-hidden .details {
  display: none;
}

/* ---------- 任务抽屉 ---------- */
.slist {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.slist__row {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  width: 100%;
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid transparent;
  border-left: 2px solid transparent;
  text-align: left;
}

.slist__row:hover,
.slist__row.is-active {
  border-color: var(--c-line);
  border-left-color: var(--c-accent);
  background: var(--c-surface-2);
}

.slist__title {
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.slist__meta {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.cancel-note {
  margin: 0;
  font-size: var(--fs-sm);
  line-height: var(--lh-snug);
  color: var(--c-text-dim);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1440px) {
  .chat-grid {
    grid-template-columns: minmax(0, 1fr) 260px;
  }
}

@media (max-width: 1100px) {
  .chat-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .details {
    display: none;
  }
}

@media (max-width: 760px) {
  .chat-head {
    align-items: flex-start;
  }

  .composer {
    padding-inline: var(--sp-4);
  }

  .composer__row {
    grid-template-columns: minmax(0, 1fr);
  }

  .composer__side {
    flex-direction: row;
  }

  .composer__side > * {
    flex: 1 1 auto;
  }

  .transcript {
    padding-inline: var(--sp-4);
  }

  .chat-head__right {
    width: 100%;
    justify-content: flex-start;
  }

  .chat-head__right :deep(.lbtn),
  .run-code {
    min-height: 40px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .msg__actions {
    transition: none;
  }

  :deep(.lamp.is-pulse) {
    animation: none;
  }
}
</style>
