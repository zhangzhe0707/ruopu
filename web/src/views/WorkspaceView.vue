<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LProgress from '@design/ui/LProgress.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import OnboardingChecklist from '@/components/OnboardingChecklist.vue'
import { client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { num, when } from '@/lib/format'

interface RunBucket {
  bucket_start: string
  runs: number
  completed: number
  failed: number
  pending_approvals: number
}

interface Overview {
  tenant: { id: string; name: string; sales_mode: string; plan: string; role: string }
  usage: { period: string; tokens_used: number; tokens_limit: number; requests: number; rpm_limit: number }
  pending_approvals: number
  documents: number
  members: number
  channel: { kind: string; model: string; configured: boolean; reason?: string }
  recent_sessions: {
    id: string
    title: string
    message_count: number
    updated_at: string
    channel: string
    status?: string
    last_reply_status?: string
  }[]
  next_schedule_at: string | null
  run_band: RunBucket[]
}

interface TaskRow {
  id: string
  title: string
  status: string
  message_count: number
  created_at: string
  updated_at: string
}

interface ApprovalRow {
  id: string
  skill_key: string
  action: string
  status: string
  requested_at: string
}

interface Billing {
  currency: string
  total_cost: number
  unpriced_models: string[]
}

interface SkillRow {
  key: string
  name: string
}

const router = useRouter()
const overview = ref<Overview | null>(null)
const tasks = ref<TaskRow[]>([])
const approvals = ref<ApprovalRow[]>([])
const billing = ref<Billing | null>(null)
const skills = ref<SkillRow[]>([])
const initialized = ref(true)
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)

async function load() {
  loading.value = true
  errorText.value = ''
  const [overviewRes, tasksRes, approvalsRes, billingRes, skillsRes, metaRes] = await Promise.allSettled([
    client.get<Overview>('/workspace/overview'),
    client.get<TaskRow[]>('/chat/sessions'),
    client.get<ApprovalRow[]>('/approvals', { params: { status: 'pending' } }),
    client.get<Billing>('/billing/summary'),
    client.get<SkillRow[]>('/skills'),
    client.get<{ initialized: boolean }>('/meta'),
  ])
  if (metaRes.status === 'fulfilled') initialized.value = Boolean(metaRes.value.data.initialized)
  if (overviewRes.status === 'fulfilled') {
    overview.value = overviewRes.value.data
    unknownError.value = false
  } else {
    overview.value = null
    const flags = flagsFrom(overviewRes.reason, '首页数据没能加载')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  }
  tasks.value = tasksRes.status === 'fulfilled' && Array.isArray(tasksRes.value.data) ? tasksRes.value.data : []
  approvals.value =
    approvalsRes.status === 'fulfilled' && Array.isArray(approvalsRes.value.data) ? approvalsRes.value.data : []
  billing.value = billingRes.status === 'fulfilled' ? billingRes.value.data : null
  skills.value = skillsRes.status === 'fulfilled' && Array.isArray(skillsRes.value.data) ? skillsRes.value.data : []
  loading.value = false
}

/** 待确认项显示能力的中文名；拿不到名字时退回 key，不编造。 */
function skillName(key: string): string {
  const hit = skills.value.find((item) => item.key === key)
  return hit && hit.name ? hit.name : key || '高风险调用'
}

onMounted(load)

/** 过去 24 小时的运行统计：直接来自 overview.run_band 的 96 个桶。 */
const window24 = computed(() => {
  const buckets = overview.value?.run_band ?? []
  return {
    runs: buckets.reduce((sum, item) => sum + item.runs, 0),
    completed: buckets.reduce((sum, item) => sum + item.completed, 0),
    failed: buckets.reduce((sum, item) => sum + item.failed, 0),
  }
})

const pendingCount = computed(() => overview.value?.pending_approvals ?? 0)

const costText = computed(() => {
  if (!billing.value) return '—'
  const symbol = billing.value.currency === 'CNY' ? '¥' : ''
  return `${symbol}${Number(billing.value.total_cost ?? 0).toFixed(2)}`
})

const headline = computed(() => {
  if (!overview.value) return '正在读取今天的概况…'
  const { completed, runs, failed } = window24.value
  if (runs === 0) {
    return '过去 24 小时还没有任务；新建一个任务，或先把资料放进知识库。'
  }
  const parts = [`过去 24 小时完成 ${completed} 次任务`]
  if (pendingCount.value > 0) parts.push(`${pendingCount.value} 件等你确认`)
  if (failed > 0) parts.push(`${failed} 次失败待复查`)
  return `${parts.join('，')}。`
})

const channelLabel = computed(() => {
  const channel = overview.value?.channel
  if (!channel) return '未知'
  if (channel.kind === 'dsh') return `DSH 内核 · ${channel.model}`
  if (channel.kind === 'tenant') return `自有模型 · ${channel.model}`
  if (channel.configured) return `平台模型 · ${channel.model}`
  return '备用通道（未接入真实模型）'
})

/** 套餐标识转中文；未知值原样显示，不硬编。 */
function planName(plan: string): string {
  if (!plan) return '标准版'
  if (plan === 'standard') return '标准版'
  if (plan === 'enterprise') return '企业版'
  return plan
}

const monthlyPct = computed(() => {
  const usage = overview.value?.usage
  if (!usage || !usage.tokens_limit) return 0
  return Math.min(100, Math.round((usage.tokens_used / usage.tokens_limit) * 1000) / 10)
})

/** 等你处理：待确认调用逐条列出；失败只有聚合口径，单独一行说明。 */
const waitingRows = computed(() => {
  const rows = approvals.value.slice(0, 5).map((item) => ({
    key: `approval-${item.id}`,
    title: skillName(item.skill_key || item.action),
    meta: `等待 ${waitText(item.requested_at)}`,
    primary: '去确认',
    primaryPath: '/approvals',
    secondary: '查看能力',
    secondaryPath: '/skills',
  }))
  if (window24.value.failed > 0) {
    rows.push({
      key: 'failed-window',
      title: `过去 24 小时有 ${window24.value.failed} 次执行失败`,
      meta: '聚合自 15 分钟运行统计',
      primary: '查看任务',
      primaryPath: '/tasks',
      secondary: '连接诊断',
      secondaryPath: '/diagnostics',
    })
  }
  return rows
})

const recentTasks = computed(() =>
  tasks.value
    .filter((item) => Number(item.message_count ?? 0) > 0)
    .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)))
    .slice(0, 6),
)

const emptyAll = computed(
  () => !loading.value && !errorText.value && window24.value.runs === 0 && recentTasks.value.length === 0,
)

function waitText(iso: string): string {
  const at = new Date(iso).getTime()
  if (Number.isNaN(at)) return '时长未知'
  const minutes = Math.max(0, Math.round((Date.now() - at) / 60000))
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} 小时`
  return `${Math.round(hours / 24)} 天`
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

function statusLabel(status: string): string {
  if (status === 'active') return '进行中'
  if (status === 'closed') return '已完成'
  if (status === 'failed') return '失败'
  if (status === 'cancelled') return '已中止'
  return status || '未开始'
}

/** 任务进度看最后一轮回复，会话 status 只表示「没被取消」，否则永远显示进行中。 */
function taskState(task: { status?: string; last_reply_status?: string }): string {
  const raw = task.last_reply_status || ''
  if (raw === 'complete') return 'closed'
  if (raw === 'failed' || raw === 'cancelled') return raw
  if (raw === 'pending' || raw === 'running' || raw === 'awaiting_approval') return 'active'
  return task.status || ''
}

/** 状态用徽标呈现：颜色只在语义处出现，扫读时不必逐字辨认。 */
function statusTone(status: string): string {
  if (status === 'closed') return 'badge badge--ok'
  if (status === 'active') return 'badge badge--info'
  if (status === 'failed' || status === 'cancelled') return 'badge badge--warn'
  return 'badge'
}

function openTask(id: string) {
  void router.push(`/chat/${id}`)
}
</script>

<template>
  <div class="view">
    <div class="view-body brief">
      <LAsyncState v-if="loading" :loading="true" :rows="8" />

      <template v-else>
        <LAsyncState
          :error="errorText"
          :unknown="unknownError"
          context="工作台"
          @retry="load"
          @refresh="load"
        />

        <OnboardingChecklist
          :initialized="initialized"
          :channel-kind="overview?.channel.kind || 'stub'"
          :documents="overview?.documents ?? 0"
          @go="(path: string) => router.push(path)"
        />

        <header class="head">
          <div class="head__id">
            <h1 class="head__title">工作台</h1>
            <p class="head__sub">
              {{ overview?.tenant.name || '当前团队' }}
              <span aria-hidden="true">·</span>
              {{ planName(overview?.tenant.plan || '') }}
              <span aria-hidden="true">·</span>
              模型来源 {{ channelLabel }}
            </p>
          </div>
          <div class="head__acts">
            <LButton variant="solid" @click="router.push('/chat')">新建任务</LButton>
            <LButton variant="outline" @click="router.push('/knowledge')">放资料</LButton>
          </div>
        </header>

        <p class="head__brief">{{ headline }}</p>

        <section class="readings" aria-label="关键读数">
          <div class="reading">
            <p class="reading__label">完成</p>
            <p class="reading__value">{{ num(window24.completed) }}<span class="reading__unit">次</span></p>
            <p class="reading__hint">过去 24 小时 · 共 {{ num(window24.runs) }} 次执行</p>
          </div>
          <div class="reading">
            <p class="reading__label">等你确认</p>
            <p class="reading__value" :class="{ 'is-attention': pendingCount > 0 }">
              {{ num(pendingCount) }}<span class="reading__unit">件</span>
            </p>
            <p class="reading__hint">{{ pendingCount > 0 ? '需要你点头才能继续' : '目前没有积压' }}</p>
          </div>
          <div class="reading">
            <p class="reading__label">本月费用</p>
            <p class="reading__value">{{ costText }}</p>
            <p class="reading__hint">
              {{ billing?.unpriced_models.length ? '含未登记单价的模型，实际费用可能更高' : '按已登记单价折算' }}
            </p>
          </div>
          <div class="reading">
            <p class="reading__label">知识文档</p>
            <p class="reading__value">{{ num(overview?.documents ?? 0) }}<span class="reading__unit">份</span></p>
            <p class="reading__hint">{{ num(overview?.members ?? 0) }} 位成员在这个团队里</p>
          </div>
        </section>

        <div class="cols">
          <div class="main">
            <section class="block">
              <div class="block__head">
                <h2 class="block__title">等你处理</h2>
                <button type="button" class="block__more" @click="router.push('/approvals')">全部</button>
              </div>

              <LEmpty v-if="waitingRows.length === 0" title="没有需要你处理的事" hint="新的高风险调用会自动出现在这里。" />

              <ul v-else class="rows">
                <li v-for="row in waitingRows" :key="row.key" class="row">
                  <div class="row__main">
                    <p class="row__title">{{ row.title }}</p>
                    <p class="row__meta">{{ row.meta }}</p>
                  </div>
                  <div class="row__acts">
                    <LButton size="sm" variant="solid" @click="router.push(row.primaryPath)">{{ row.primary }}</LButton>
                    <LButton size="sm" variant="plain" @click="router.push(row.secondaryPath)">{{ row.secondary }}</LButton>
                  </div>
                </li>
              </ul>
            </section>

            <section class="block">
              <div class="block__head">
                <h2 class="block__title">最近完成</h2>
                <button type="button" class="block__more" @click="router.push('/tasks')">全部任务</button>
              </div>

              <div v-if="emptyAll" class="starter">
                <p class="starter__title">还没有任务</p>
                <p class="starter__hint">把第一件事交给 Agent：它会记录过程、引用和费用。</p>
                <div class="starter__acts">
                  <LButton variant="solid" @click="router.push('/chat')">新建任务</LButton>
                  <LButton variant="plain" @click="router.push('/knowledge')">先放资料进知识库</LButton>
                </div>
              </div>

              <LEmpty
                v-else-if="recentTasks.length === 0"
                title="最近没有完成的任务"
                hint="发起一个任务后，这里会显示它的状态与耗时。"
              />

              <table v-else class="ledger">
                <thead>
                  <tr>
                    <th scope="col">任务名</th>
                    <th scope="col">状态</th>
                    <th scope="col" class="is-right" title="创建到最近更新的时间跨度，不是单次执行时长">用时</th>
                    <th scope="col" class="is-right" title="按任务归集费用暂未开放，本月费用见上方读数">费用</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="task in recentTasks" :key="task.id" @click="openTask(task.id)">
                    <td>
                      <!-- 行点击只服务鼠标；键盘用户用这个按钮打开任务 -->
                      <button type="button" class="ledger__open" @click.stop="openTask(task.id)">
                        <span class="ledger__name">{{ task.title || '未命名任务' }}</span>
                      </button>
                      <span class="ledger__sub">{{ num(task.message_count) }} 条消息 · {{ when(task.updated_at) }}</span>
                    </td>
                    <td><span :class="statusTone(taskState(task))">{{ statusLabel(taskState(task)) }}</span></td>
                    <td class="is-right is-mono">{{ spanText(task) }}</td>
                    <td class="is-right is-mono" title="按任务归集费用暂未开放">—</td>
                  </tr>
                </tbody>
              </table>

              <p v-if="recentTasks.length" class="footnote">
                费用按任务归集暂未开放，因此该列为「—」；本月总额见上方读数。
              </p>
            </section>
          </div>

          <aside class="aside" aria-label="团队与配额">
            <dl class="facts">
              <div class="fact">
                <dt>下次定时执行</dt>
                <dd>{{ overview?.next_schedule_at ? when(overview.next_schedule_at) : '未设置' }}</dd>
              </div>
              <div class="fact">
                <dt>模型来源</dt>
                <dd>{{ channelLabel }}</dd>
              </div>
              <div class="fact">
                <dt>本月额度</dt>
                <dd>
                  {{ monthlyPct }}%
                  <LProgress :value="monthlyPct" :max="100" />
                  <span class="fact__hint">
                    {{ num(overview?.usage.tokens_used ?? 0) }} / {{ num(overview?.usage.tokens_limit ?? 0) }} tokens
                  </span>
                </dd>
              </div>
              <div class="fact">
                <dt>团队规模</dt>
                <dd>{{ num(overview?.members ?? 0) }} 位成员 · {{ num(overview?.documents ?? 0) }} 份资料</dd>
              </div>
            </dl>
            <div class="aside__acts">
              <LButton variant="plain" block @click="router.push('/models')">模型接入</LButton>
              <LButton variant="plain" block @click="router.push('/usage')">用量与费用</LButton>
            </div>
          </aside>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.brief {
  max-width: var(--w-content);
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

/* ---------- 页头 ---------- */
.head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-5);
  flex-wrap: wrap;
}

.head__id {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.head__title {
  font-family: var(--f-display);
  font-size: var(--fs-display);
  font-weight: 700;
  line-height: var(--lh-tight);
  letter-spacing: var(--ls-display);
  color: var(--c-text);
}

.head__sub {
  font-size: var(--fs-sm);
  color: var(--c-text-mute);
}

.head__acts {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.head__brief {
  color: var(--c-text-dim);
  font-size: var(--fs-body);
  line-height: var(--lh-snug);
}

/* ---------- 读数卡 ---------- */
.readings {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--sp-4);
}

.reading {
  padding: var(--sp-5) var(--sp-6);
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
  margin-top: 6px;
  font-family: var(--f-display);
  font-variant-numeric: tabular-nums;
  font-size: 30px;
  font-weight: 700;
  letter-spacing: var(--ls-tight);
  line-height: 1.15;
  color: var(--c-text);
}

.reading__value.is-attention {
  color: var(--c-attention);
}

.reading__unit {
  margin-left: 4px;
  font-size: var(--fs-sm);
  color: var(--c-text-mute);
}

.reading__hint {
  margin-top: 6px;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

/* ---------- 两栏 ---------- */
.cols {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: var(--sp-4);
  align-items: start;
}

.block {
  padding: var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.block + .block {
  margin-top: var(--sp-4);
}

.block__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  padding-bottom: var(--sp-4);
}

.block__title {
  font-size: var(--fs-sm);
  font-weight: 600;
  letter-spacing: var(--ls-tight);
  color: var(--c-text);
}

.block__more {
  font-size: var(--fs-meta);
  color: var(--c-accent);
  text-decoration: none;
}

.block__more:hover {
  color: var(--c-accent-hover);
  text-decoration: underline;
}

.block__more:active {
  color: var(--c-accent-press);
}

/* ---------- 等你处理 ---------- */
.rows {
  display: flex;
  flex-direction: column;
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-5);
  padding: var(--sp-3) 0;
  border-bottom: 1px solid var(--c-line);
}

.row:last-child {
  border-bottom: 0;
  padding-bottom: 0;
}

.row__title {
  font-size: var(--fs-body);
  color: var(--c-text);
}

.row__meta {
  margin-top: 2px;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.row__acts {
  display: flex;
  gap: var(--sp-2);
  flex: none;
}

/* ---------- 最近完成（账页） ---------- */
.ledger {
  width: 100%;
  border-collapse: collapse;
}

.ledger th {
  padding: 0 var(--sp-3) var(--sp-2) 0;
  border-bottom: 1px solid var(--c-line);
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
  text-align: left;
}

.ledger td {
  padding: 10px var(--sp-3) 10px 0;
  border-bottom: 1px solid var(--c-line);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
  vertical-align: middle;
}

.ledger tbody tr {
  cursor: pointer;
}

.ledger tbody tr:hover td {
  background: var(--c-surface-2);
}

.ledger .is-right {
  text-align: right;
}

.ledger__open {
  display: block;
  max-width: 100%;
  padding: 0;
  border: 0;
  background: none;
  text-align: left;
  cursor: pointer;
}

.ledger__open:hover .ledger__name {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.ledger__open:focus-visible {
  outline: 1px solid var(--c-signal);
  outline-offset: 2px;
}

.ledger__name {
  display: block;
  color: var(--c-text);
}

.ledger__sub {
  display: block;
  margin-top: 2px;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.footnote {
  padding-top: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

/* ---------- 空态 ---------- */
.starter {
  padding: var(--sp-6) 0;
}

.starter__title {
  font-family: var(--f-display);
  font-size: var(--fs-lead);
  font-weight: 600;
  color: var(--c-text);
}

.starter__hint {
  margin-top: var(--sp-2);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.starter__acts {
  display: flex;
  gap: var(--sp-3);
  margin-top: var(--sp-4);
}

/* ---------- 边注 ---------- */
.aside {
  padding: var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.fact {
  padding: var(--sp-3) 0;
  border-bottom: 1px solid var(--c-line);
}

.fact:first-child {
  padding-top: 0;
}

.fact dt {
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
}

.fact dd {
  margin: 4px 0 0;
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.fact__hint {
  display: block;
  margin-top: 4px;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.aside__acts {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: var(--sp-3);
}

/* 边注里的次级入口做成行内链接的形态，不要和主行动抢按钮感 */
.aside__acts :deep(.lbtn) {
  justify-content: flex-start;
  height: var(--h-ctl);
  padding: 0 8px;
  border: 0;
  box-shadow: none;
  color: var(--c-accent);
  font-weight: 500;
}

.aside__acts :deep(.lbtn:hover) {
  background: var(--c-accent-wash);
  color: var(--c-accent-hover);
}

@media (max-width: 1000px) {
  .cols {
    grid-template-columns: minmax(0, 1fr);
    gap: var(--sp-6);
  }

  .aside {
    border-left: 0;
    border-top: 1px solid var(--c-line);
    padding-left: 0;
    padding-top: var(--sp-5);
  }
}

@media (max-width: 760px) {
  .readings {
    grid-template-columns: minmax(0, 1fr);
  }

  .reading {
    padding: var(--sp-4) 0;
  }

  .reading + .reading {
    padding-left: 0;
    border-left: 0;
    border-top: 1px solid var(--c-line);
  }

  .head__title {
    font-size: 30px;
  }
}
</style>
