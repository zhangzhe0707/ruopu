<script setup lang="ts">
/** 运行观测：检索质量、模型用量、流程运行、告警、日志与答案复核。 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { num, when } from '@/lib/format'
import { notify } from '@design/lib/toast'

interface Retrieval {
  searches: number
  answered: number
  refused: number
  avg_top_score: number
  refusal_rate: number
}

interface UsageItem {
  day: string
  model: string
  requests: number
  tokens: number
  failures: number
}

interface WorkflowItem {
  day: string
  workflow_id: string
  runs: number
  succeeded: number
  failed: number
  avg_duration_ms: number
}

interface AlertEvent {
  id: string
  rule_key: string
  metric: string
  value: number
  threshold: number
  status: string
  detail: string
  created_at: string
}

interface LogRow {
  id: string
  level: string
  source: string
  message: string
  trace_id: string
  turn_id: string
  at: string
}

interface FeedbackItem {
  message_id: string
  rating: string
  comment: string
  content: string
  verdict: string
}

interface TraceRow {
  trace_id: string
  spans: number
  total_ms: number
  errors: number
  last_at: string
}

const router = useRouter()
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const retrieval = ref<Retrieval | null>(null)
const usage = ref<UsageItem[]>([])
const totalTokens = ref(0)
const workflows = ref<WorkflowItem[]>([])
const alerts = ref<AlertEvent[]>([])
const logs = ref<LogRow[]>([])
const feedback = ref<FeedbackItem[]>([])
const traces = ref<TraceRow[]>([])
const keyword = ref('')
const level = ref('')
const levelOptions = [
  { value: '', label: '全部级别' },
  { value: 'info', label: 'info' },
  { value: 'warn', label: 'warn' },
  { value: 'error', label: 'error' },
]

const openAlerts = computed(() => alerts.value.filter((row) => row.status === 'open'))
const failedRuns = computed(() => workflows.value.reduce((sum, row) => sum + row.failed, 0))
const unreviewed = computed(() => feedback.value.filter((row) => row.verdict === 'unreviewed').length)

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [r, u, w, a, l, f, t] = await Promise.all([
      client.get<Retrieval>('/observability/retrieval'),
      client.get<{ items: UsageItem[]; total_tokens: number }>('/observability/model-usage'),
      client.get<{ items: WorkflowItem[] }>('/observability/workflows'),
      client.get<{ events: AlertEvent[] }>('/observability/alerts'),
      client.get<LogRow[]>('/observability/logs', { params: { keyword: keyword.value, level: level.value } }),
      client.get<{ items: FeedbackItem[] }>('/observability/feedback'),
      client.get<TraceRow[]>('/observability/traces', { params: { limit: 20 } }),
    ])
    retrieval.value = r.data
    usage.value = u.data.items
    totalTokens.value = u.data.total_tokens
    workflows.value = w.data.items
    alerts.value = a.data.events
    logs.value = l.data
    feedback.value = f.data.items
    traces.value = t.data
  } catch (error) {
    const flags = flagsFrom(error, '读取观测数据失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function evaluateAlerts() {
  try {
    const { data } = await client.post<{ triggered: { rule: string }[] }>(
      '/observability/alerts/evaluate',
    )
    notify.ok(data.triggered.length ? `触发 ${data.triggered.length} 条告警` : '没有触发告警')
    await load()
  } catch (error) {
    notify.error(apiError(error, '告警检查失败'))
  }
}

async function ack(id: string) {
  try {
    await client.post(`/observability/alerts/${id}/ack`)
    notify.ok('已确认')
    await load()
  } catch (error) {
    notify.error(apiError(error, '确认失败'))
  }
}

async function review(item: FeedbackItem) {
  const note = window.prompt('复核说明（错误在哪里）') ?? ''
  try {
    await client.post(`/observability/feedback/${item.message_id}/review`, {
      verdict: 'incorrect',
      note,
    })
    notify.ok('已标记为不准确')
    await load()
  } catch (error) {
    notify.error(apiError(error, '复核失败'))
  }
}

async function exportLogs() {
  try {
    const response = await client.get('/observability/logs/export', {
      params: { keyword: keyword.value, level: level.value },
      responseType: 'blob',
    })
    const url = URL.createObjectURL(response.data as Blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'ruopu-logs.csv'
    link.click()
    URL.revokeObjectURL(url)
  } catch (error) {
    notify.error(apiError(error, '导出失败'))
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="OBSERVABILITY"
        title="运行观测"
        description="检索是否可靠、模型花了多少、流程是否稳、哪里在报警——都在这一页。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" :loading="loading" @click="load">刷新</LButton>
          <LButton size="sm" variant="outline" @click="evaluateAlerts">运行告警检查</LButton>
          <LButton size="sm" variant="plain" @click="router.push('/observability/traces')">链路追踪</LButton>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="4"
        context="Observability"
        @retry="load"
        @refresh="load"
      />
      <template v-if="!loading && !errorText && !unknownError">
        <section class="stats">
          <div>
            <span>检索拒绝率</span>
            <b>{{ retrieval ? Math.round(retrieval.refusal_rate * 100) : 0 }}%</b>
            <small>{{ retrieval?.searches ?? 0 }} 次检索 · 平均相关度 {{ retrieval?.avg_top_score ?? 0 }}</small>
          </div>
          <div>
            <span>模型 token</span>
            <b>{{ num(totalTokens) }}</b>
            <small>{{ usage.reduce((sum, row) => sum + row.requests, 0) }} 次请求</small>
          </div>
          <div>
            <span>流程失败</span>
            <b :class="{ warn: failedRuns > 0 }">{{ failedRuns }}</b>
            <small>{{ workflows.reduce((sum, row) => sum + row.runs, 0) }} 次运行</small>
          </div>
          <div>
            <span>待处理告警</span>
            <b :class="{ warn: openAlerts.length > 0 }">{{ openAlerts.length }}</b>
            <small>{{ unreviewed }} 条差评待复核</small>
          </div>
        </section>

        <section class="block">
          <h2>模型用量</h2>
          <table v-if="usage.length">
            <thead><tr><th scope="col">日期</th><th scope="col">模型</th><th scope="col">请求</th><th scope="col">tokens</th><th scope="col">失败</th></tr></thead>
            <tbody>
              <tr v-for="row in usage" :key="row.day + row.model">
                <td class="mono">{{ row.day }}</td>
                <td class="mono">{{ row.model }}</td>
                <td>{{ row.requests }}</td>
                <td>{{ num(row.tokens) }}</td>
                <td>{{ row.failures }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="sub">还没有调用记录。</p>
        </section>

        <section class="block">
          <h2>流程运行</h2>
          <table v-if="workflows.length">
            <thead><tr><th scope="col">日期</th><th scope="col">流程</th><th scope="col">运行</th><th scope="col">成功</th><th scope="col">失败</th><th scope="col">平均耗时</th></tr></thead>
            <tbody>
              <tr v-for="row in workflows" :key="row.day + row.workflow_id">
                <td class="mono">{{ row.day }}</td>
                <td class="mono">{{ row.workflow_id.slice(-8) }}</td>
                <td>{{ row.runs }}</td>
                <td>{{ row.succeeded }}</td>
                <td>{{ row.failed }}</td>
                <td>{{ Math.round(row.avg_duration_ms) }}ms</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="sub">还没有流程运行记录。</p>
        </section>

        <section class="block">
          <h2>告警</h2>
          <ul v-if="alerts.length" class="alerts">
            <li v-for="row in alerts" :key="row.id">
              <b>{{ row.rule_key }}</b>
              <span class="sub">{{ row.detail }}</span>
              <span class="state-cell">
                <i :class="['dot', row.status === 'open' ? 'open' : 'off']" aria-hidden="true" />
                {{ row.status === 'open' ? '待处理' : '已确认' }}
              </span>
              <span class="sub">{{ when(row.created_at) }}</span>
              <LButton v-if="row.status === 'open'" size="sm" variant="plain" @click="ack(row.id)">确认</LButton>
            </li>
          </ul>
          <p v-else class="sub">没有告警记录。</p>
        </section>

        <section class="block">
          <h2>差评复核</h2>
          <ul v-if="feedback.length" class="feedback">
            <li v-for="row in feedback" :key="row.message_id">
              <span class="state-cell">
                <i :class="['dot', row.rating === 'down' ? 'open' : 'off']" aria-hidden="true" />
                {{ row.rating === 'down' ? '差评' : '好评' }}
              </span>
              <p class="feedback__text">{{ row.content || '（无内容）' }}</p>
              <span class="sub">{{ row.verdict === 'unreviewed' ? '待复核' : row.verdict }}</span>
              <LButton
                v-if="row.verdict === 'unreviewed'"
                size="sm"
                variant="plain"
                @click="review(row)"
              >标记不准确</LButton>
            </li>
          </ul>
          <p v-else class="sub">还没有用户反馈。</p>
        </section>

        <section class="block">
          <div class="block__head">
            <h2>日志</h2>
            <div class="filters">
              <LInput v-model="keyword" aria-label="日志关键词" placeholder="关键词" @keyup.enter="load" />
              <LSegmented v-model="level" :options="levelOptions" size="sm" mode="filter" label="日志级别" @update:model-value="load" />
              <LButton size="sm" variant="outline" @click="exportLogs">导出 CSV</LButton>
            </div>
          </div>
          <table v-if="logs.length">
            <thead><tr><th scope="col">时间</th><th scope="col">级别</th><th scope="col">来源</th><th scope="col">消息</th><th scope="col">trace</th></tr></thead>
            <tbody>
              <tr v-for="row in logs" :key="row.id">
                <td class="mono">{{ when(row.at) }}</td>
                <td>{{ row.level }}</td>
                <td>{{ row.source }}</td>
                <td>{{ row.message }}</td>
                <td class="mono">{{ row.trace_id ? row.trace_id.slice(-8) : '—' }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="sub">没有匹配的日志。</p>
        </section>

        <section class="block">
          <h2>最近链路</h2>
          <ul v-if="traces.length" class="traces">
            <li v-for="row in traces" :key="row.trace_id">
              <button type="button" class="link" @click="router.push(`/observability/traces?trace=${row.trace_id}`)">
                {{ row.trace_id.slice(-10) }}
              </button>
              <span class="sub">{{ row.spans }} 个 span · {{ row.total_ms }}ms</span>
              <span v-if="row.errors" class="warn">{{ row.errors }} 个异常</span>
              <span class="sub">{{ when(row.last_at) }}</span>
            </li>
          </ul>
          <p v-else class="sub">还没有链路记录；发起一次对话后会自动产生。</p>
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.alert {
  padding: var(--sp-3) var(--sp-4);
  border-left: 3px solid var(--c-fault);
  background: var(--c-surface-2);
}

.stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.stats div {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--sp-4);
  border-right: 1px solid var(--c-line);
}

.stats div:last-child {
  border-right: 0;
}

.stats span {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.stats b {
  font-family: var(--f-mono);
  font-size: 22px;
}

.stats b.warn,
.warn {
  color: var(--c-attention);
}

.stats small,
.sub {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.block {
  margin-top: var(--sp-5);
  padding: var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.block h2 {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-body);
}

.block__head {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.filters {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
  flex-wrap: wrap;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);
}

th,
td {
  padding: 6px 8px;
  border-bottom: 1px solid var(--c-line);
  text-align: left;
}

th {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  font-weight: 500;
}

.alerts,
.feedback,
.traces {
  margin: 0;
  padding: 0;
  list-style: none;
}

.alerts li,
.feedback li,
.traces li {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: 8px 0;
  border-bottom: 1px solid var(--c-line);
}

.feedback__text {
  margin: 0;
  flex: 1 1 auto;
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-ok);
}

.dot.open {
  background: var(--c-fault);
}

.dot.off {
  background: var(--c-line-strong);
}

.link {
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--c-accent);
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  cursor: pointer;
}

@media (max-width: 900px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
