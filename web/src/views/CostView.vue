<script setup lang="ts">
/** 成本与账单：计量器、价格版本、成本分摊、账单与导出、预算告警、成本分析、计量对账。 */
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LSelect from '@design/ui/LSelect.vue'
import LTable from '@design/ui/LTable.vue'
import LTag from '@design/ui/LTag.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { num, when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface Summary {
  currency: string
  total_cost: number
  by_model: { model: string; total_tokens: number; calls: number; cost: number; priced: boolean }[]
  unpriced_models: string[]
}

interface MeterRow {
  name: string
  dimension: string
  unit: string
  enabled: boolean
  note: string
}

interface PriceVersion {
  version: number
  models: number
  note: string
  status: string
  at: string
}

interface AllocationRow {
  run_id: string
  dimension: string
  key: string
  total_tokens: number
  calls: number
  cost: number
  currency: string
  priced: boolean
  at: string
}

interface InvoiceLine {
  label: string
  dimension: string
  quantity: number
  amount: number
}

interface Invoice {
  id: string
  number: string
  period_start: string
  period_end: string
  total: number
  currency: string
  status: string
  issued_at: string | null
  note: string
  lines: InvoiceLine[]
}

interface BudgetRow {
  scope: string
  key: string
  limit_amount: number
  currency: string
  threshold: number
  used: number
  ratio: number
  alert: boolean
  exceeded: boolean
  enabled: boolean
}

interface Analysis {
  id: string
  window_days: number
  total_cost: number
  total_tokens: number
  by_model: { key: string; tokens: number; calls: number; cost: number; share: number }[]
  by_member: { key: string; tokens: number; calls: number; cost: number; share: number }[]
  unpriced_models: string[]
  at: string
}

interface CorrectionRow {
  id: string
  usage_id: string
  delta_tokens: number
  delta_cost: number
  reason: string
  actor: string
  status: string
  at: string
}

interface Reconcile {
  usage_tokens: number
  allocation_tokens: number
  correction_tokens: number
  expected_tokens: number
  difference: number
  balanced: boolean
  note: string
}

const section = ref('price')
const sections = [
  { label: '价格', value: 'price' },
  { label: '分摊', value: 'alloc' },
  { label: '账单', value: 'invoice' },
  { label: '预算', value: 'budget' },
  { label: '分析', value: 'analysis' },
  { label: '计量与对账', value: 'meter' },
]

const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)

const summary = ref<Summary | null>(null)
const meters = ref<MeterRow[]>([])
const versions = ref<PriceVersion[]>([])

/** 表格里不要直接渲染 false：布尔值对读者没有意义，换成可读标签。 */
const byModelRows = computed(() =>
  (summary.value?.by_model ?? []).map((row) => ({
    ...row,
    cost: Number(row.cost ?? 0).toFixed(2),
    priced: row.priced ? '已定价' : '未定价',
  })),
)

/** 金额统一成「¥1,234.56」；非人民币才带币种代码。 */
const totalCostText = computed(() => {
  const value = Number(summary.value?.total_cost ?? 0)
  const text = value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  return summary.value?.currency === 'CNY' ? `¥${text}` : `${text} ${summary.value?.currency ?? ''}`.trim()
})
const allocations = ref<AllocationRow[]>([])
const invoices = ref<Invoice[]>([])
const budgets = ref<BudgetRow[]>([])
const analyses = ref<Analysis[]>([])
const corrections = ref<CorrectionRow[]>([])
const reconcile = ref<Reconcile | null>(null)

const meterForm = reactive({ name: 'tokens', dimension: 'total_tokens', unit: 'tokens', note: '' })
const allocForm = reactive({ dimension: 'model' })
const invoiceForm = reactive({ start: '', end: '', note: '' })
const budgetForm = reactive({ scope: 'tenant', key: '', limit_amount: '100', threshold: '80' })
const analysisForm = reactive({ window_days: '30', note: '' })
const correctionForm = reactive({ usage_id: '', delta_tokens: '', delta_cost: '', reason: '' })
const invoiceEditor = useForm()
const budgetEditor = useForm()
const analysisEditor = useForm()
const correctionEditor = useForm()

const meterColumns = [
  { key: 'name', title: '计量器', width: '160px', mono: true },
  { key: 'dimension', title: '维度', width: '140px', mono: true },
  { key: 'unit', title: '单位', width: '100px', mono: true },
  { key: 'enabled', title: '状态', width: '90px' },
  { key: 'note', title: '说明', grow: true },
]

const versionColumns = [
  { key: 'version', title: '版本', width: '80px', mono: true },
  { key: 'models', title: '模型数', width: '90px', mono: true },
  { key: 'at', title: '生成时间', width: '170px', mono: true },
  { key: 'note', title: '说明', grow: true },
]

const allocColumns = [
  { key: 'key', title: '对象', grow: true },
  { key: 'dimension', title: '维度', width: '90px' },
  { key: 'total_tokens', title: 'tokens', width: '110px', mono: true },
  { key: 'cost', title: '费用', width: '100px', mono: true },
  { key: 'run_id', title: '批次', width: '190px', mono: true },
]

const invoiceColumns = [
  { key: 'number', title: '账单号', width: '170px', mono: true },
  { key: 'period', title: '周期', width: '220px', mono: true },
  { key: 'total', title: '金额', width: '100px', mono: true },
  { key: 'status', title: '状态', width: '90px' },
  { key: 'actions', title: '', width: '110px', align: 'right' as const },
]

const budgetColumns = [
  { key: 'target', title: '范围', width: '200px' },
  { key: 'limit_amount', title: '限额', width: '100px', mono: true },
  { key: 'used', title: '已用', width: '100px', mono: true },
  { key: 'ratio', title: '占比', width: '90px', mono: true },
  { key: 'state', title: '状态', width: '110px' },
]

const analysisModelColumns = [
  { key: 'key', title: '模型', grow: true },
  { key: 'tokens', title: 'tokens', width: '110px', mono: true },
  { key: 'cost', title: '费用', width: '100px', mono: true },
  { key: 'share', title: '占比', width: '90px', mono: true },
]

const correctionColumns = [
  { key: 'usage_id', title: '流水', width: '190px', mono: true },
  { key: 'delta_tokens', title: '差额 tokens', width: '110px', mono: true },
  { key: 'delta_cost', title: '差额费用', width: '100px', mono: true },
  { key: 'reason', title: '原因', grow: true },
  { key: 'at', title: '时间', width: '170px', mono: true },
]

const invoiceTableRows = computed(() =>
  invoices.value.map((row) => ({
    id: row.id,
    number: row.number,
    period: `${row.period_start.slice(0, 10)} → ${row.period_end.slice(0, 10)}`,
    total: row.total,
    status: row.status,
  })),
)

const budgetTableRows = computed(() =>
  budgets.value.map((row) => ({
    target: row.scope === 'tenant' ? '整个团队' : `${row.scope}：${row.key}`,
    limit_amount: row.limit_amount,
    used: row.used,
    ratio: `${row.ratio}%`,
    state: row.exceeded ? '已超预算' : row.alert ? '接近上限' : row.enabled ? '正常' : '已停用',
  })),
)

const latestAnalysis = computed(() => analyses.value[0] ?? null)

function defaultPeriod() {
  const now = new Date()
  const start = new Date(now.getFullYear(), now.getMonth(), 1)
  const end = new Date(now.getFullYear(), now.getMonth() + 1, 1)
  const iso = (value: Date) => value.toISOString().slice(0, 10)
  invoiceForm.start = iso(start)
  invoiceForm.end = iso(end)
}

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [sum, met, ver, alloc, inv, bud, ana, corr, rec] = await Promise.all([
      client.get<Summary>('/billing/summary'),
      client.get<MeterRow[]>('/billing/meters'),
      client.get<PriceVersion[]>('/billing/price-versions'),
      client.get<AllocationRow[]>('/billing/allocations?limit=100'),
      client.get<Invoice[]>('/billing/invoices'),
      client.get<BudgetRow[]>('/billing/budgets'),
      client.get<Analysis[]>('/billing/analysis?limit=10'),
      client.get<CorrectionRow[]>('/billing/corrections?limit=100'),
      client.get<Reconcile>('/billing/corrections/reconcile'),
    ])
    summary.value = sum.data
    meters.value = met.data
    versions.value = ver.data
    allocations.value = alloc.data
    invoices.value = inv.data
    budgets.value = bud.data
    analyses.value = ana.data
    corrections.value = corr.data
    reconcile.value = rec.data
  } catch (error) {
    const flags = flagsFrom(error, '成本数据加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function saveMeter() {
  try {
    await client.post('/billing/meters', { ...meterForm })
    notify.ok('计量器已保存')
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存计量器失败'))
  }
}

async function snapshotPrices() {
  try {
    const { data } = await client.post('/billing/price-versions', { note: '手动快照' })
    notify.ok(`已生成价格目录版本 v${data.version}（${data.models} 个模型）`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '生成价格版本失败'))
  }
}

async function runAllocation() {
  try {
    const { data } = await client.post('/billing/allocations', { dimension: allocForm.dimension })
    notify.ok(
      `分摊完成：${data.lines.length} 行，合计 ${data.total_cost} ${data.currency}` +
        (data.unpriced.length ? `；${data.unpriced.length} 个模型未登记单价` : ''),
    )
    await load()
  } catch (error) {
    notify.error(apiError(error, '成本分摊失败'))
  }
}

async function issueInvoice() {
  if (
    !invoiceEditor.check(invoiceForm, {
      start: [{ kind: 'required', label: '周期开始' }],
      end: [
        { kind: 'required', label: '周期结束' },
        // 账单是按区间汇总的，倒着填会生成一张空账单
        { kind: 'pattern', re: /^\d{4}-\d{2}-\d{2}$/, message: t('form.dateFormat') },
      ],
    })
  ) {
    return
  }
  if (invoiceForm.end < invoiceForm.start) {
    invoiceEditor.errors.end = t('form.dateOrder')
    return
  }
  try {
    const { data } = await client.post('/billing/invoices', {
      period_start: `${invoiceForm.start}T00:00:00`,
      period_end: `${invoiceForm.end}T00:00:00`,
      note: invoiceForm.note,
    })
    notify.ok(`账单 ${data.number} 已生成，金额 ${data.total} ${data.currency}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '生成账单失败'))
  }
}

async function exportInvoice(invoiceId: string) {
  try {
    const response = await client.get(`/billing/invoices/${invoiceId}/export.csv`, {
      responseType: 'blob',
    })
    const url = URL.createObjectURL(response.data as Blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${invoiceId}.csv`
    link.click()
    URL.revokeObjectURL(url)
    notify.ok('账单明细已下载')
  } catch (error) {
    notify.error(apiError(error, '导出账单失败'))
  }
}

async function saveBudget() {
  const scoped = budgetForm.scope !== 'tenant'
  if (
    !budgetEditor.check(budgetForm, {
      key: scoped ? [{ kind: 'required', label: '对象' }] : [],
      limit_amount: [{ kind: 'number', min: 0.01, message: t('form.limitPositive') }],
      threshold: [{ kind: 'number', min: 1, max: 100, integer: true, message: t('form.thresholdRange') }],
    })
  ) {
    return
  }
  try {
    const { data } = await client.post('/billing/budgets', {
      scope: budgetForm.scope,
      key: budgetForm.key,
      limit_amount: Number(budgetForm.limit_amount),
      threshold: Number(budgetForm.threshold),
    })
    notify.ok(
      `预算已保存：已用 ${data.used} / 限额 ${data.limit_amount}` +
        (data.exceeded ? '（已超预算）' : data.alert ? '（接近上限）' : ''),
    )
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存预算失败'))
  }
}

async function buildAnalysis() {
  if (
    !analysisEditor.check(analysisForm, {
      window_days: [{ kind: 'number', min: 1, max: 365, integer: true, message: t('form.windowRange') }],
    })
  ) {
    return
  }
  try {
    const { data } = await client.post('/billing/analysis', {
      window_days: Number(analysisForm.window_days),
      note: analysisForm.note,
    })
    notify.ok(`分析已生成：${data.window_days} 天内 ${data.total_cost} ${summary.value?.currency ?? 'CNY'}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '生成分析失败'))
  }
}

async function addCorrection() {
  if (
    !correctionEditor.check(correctionForm, {
      usage_id: [{ kind: 'required', label: '用量流水号' }],
      delta_tokens: [{ kind: 'number', integer: true, message: t('form.deltaTokens') }],
      delta_cost: [{ kind: 'number', message: t('form.deltaCost') }],
      reason: [{ kind: 'required', label: '更正原因' }, { kind: 'length', max: 400 }],
    })
  ) {
    return
  }
  try {
    await client.post('/billing/corrections', {
      usage_id: correctionForm.usage_id.trim(),
      delta_tokens: Number(correctionForm.delta_tokens || 0),
      delta_cost: Number(correctionForm.delta_cost || 0),
      reason: correctionForm.reason.trim(),
    })
    notify.ok('更正已追加；原始流水未改动，对账会体现差额')
    correctionForm.usage_id = ''
    correctionForm.delta_tokens = ''
    correctionForm.delta_cost = ''
    correctionForm.reason = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '登记更正失败'))
  }
}

onMounted(async () => {
  defaultPeriod()
  await load()
})
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="COST"
        title="成本与账单"
        description="价格目录版本、成本分摊、账单与导出、预算告警、成本分析与计量对账。"
      >
        <template #actions>
          <LButton size="sm" variant="outline" :loading="loading" @click="load">刷新</LButton>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="5"
        context="Cost"
        @retry="load"
        @refresh="load"
      />

      <div v-if="summary" class="facts">
        <div class="fact">
          <span class="fact__label">累计费用</span>
          <span class="fact__value">{{ totalCostText }}</span>
        </div>
        <div class="fact">
          <span class="fact__label">已登记单价的模型</span>
          <span class="fact__value">{{ summary.by_model.filter((row) => row.priced).length }} / {{ summary.by_model.length }}</span>
        </div>
        <div class="fact">
          <span class="fact__label">未定价模型</span>
          <span class="fact__value">{{ summary.unpriced_models.length || '无' }}</span>
        </div>
        <div class="fact">
          <span class="fact__label">价格目录版本</span>
          <span class="fact__value">{{ versions[0]?.version ?? '—' }}</span>
        </div>
      </div>
      <p v-if="summary?.unpriced_models.length" class="hint">
        未登记单价：{{ summary.unpriced_models.join('、') }}（这些模型的成本按 0 计，账单会偏低）
      </p>

      <LSegmented v-model="section" :options="sections" size="sm" label="费用分区" />

      <template v-if="!loading && !errorText && !unknownError">
        <section v-if="section === 'price'" class="pane">
          <div class="pane__head">
            <h2 class="pane__title">价格目录</h2>
            <LButton size="sm" variant="solid" @click="snapshotPrices">生成价格版本快照</LButton>
          </div>
          <p class="hint">改价时也会自动生成快照，历史账单可按当时口径回溯。</p>
          <LEmpty v-if="!versions.length" title="还没有价格版本" hint="先登记模型单价，再生成快照。" compact />
          <LTable label="价格目录" v-else :columns="versionColumns" :rows="versions as unknown as Record<string, unknown>[]" />

          <h3 class="pane__sub">按模型汇总</h3>
          <LEmpty v-if="!summary?.by_model.length" title="还没有调用记录" compact />
          <LTable label="按模型汇总"
            v-else
            :columns="[
              { key: 'model', title: '模型', grow: true, mono: true },
              { key: 'total_tokens', title: 'tokens', width: '120px', mono: true },
              { key: 'calls', title: '调用', width: '90px', mono: true },
              { key: 'cost', title: '费用', width: '100px', mono: true },
              { key: 'priced', title: '单价', width: '90px' },
            ]"
            :rows="byModelRows"
          />
        </section>

        <section v-else-if="section === 'alloc'" class="pane">
          <h2 class="pane__title">成本分摊</h2>
          <div class="form">
            <LField label="分摊维度" hint="按模型、成员或任务（会话）归集本月用量与成本">
              <LSelect
                v-model="allocForm.dimension"
                :options="[
                  { label: '按模型', value: 'model' },
                  { label: '按成员', value: 'member' },
                  { label: '按任务', value: 'task' },
                ]"
              />
            </LField>
            <LButton size="sm" variant="solid" @click="runAllocation">运行分摊</LButton>
          </div>
          <LEmpty v-if="!allocations.length" title="还没有分摊结果" hint="运行一次分摊即可按维度查看成本。" compact />
          <LTable label="成本分摊" v-else :columns="allocColumns" :rows="allocations as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else-if="section === 'invoice'" class="pane">
          <h2 class="pane__title">账单</h2>
          <div class="form">
            <div class="two">
              <LField label="周期开始" name="start" :error="invoiceEditor.errors.start" required>
                <LInput v-model="invoiceForm.start" type="date" />
              </LField>
              <LField label="周期结束" name="end" :error="invoiceEditor.errors.end" required>
                <LInput v-model="invoiceForm.end" type="date" />
              </LField>
            </div>
            <LField label="备注">
              <LInput v-model="invoiceForm.note" placeholder="可选" />
            </LField>
            <LButton size="sm" variant="solid" @click="issueInvoice">生成账单</LButton>
          </div>
          <LEmpty v-if="!invoices.length" title="还没有账单" hint="账单按周期汇总模型成本，可导出明细 CSV。" compact />
          <template v-else>
            <LTable label="账单"
              :columns="invoiceColumns"
              :rows="invoiceTableRows as unknown as Record<string, unknown>[]"
            >
              <template #cell-actions="{ row }">
                <LButton size="sm" variant="plain" @click="exportInvoice(String(row.id))">导出 CSV</LButton>
              </template>
            </LTable>
            <div class="invoice-detail">
              <h3 class="pane__sub">{{ invoices[0].number }} 明细</h3>
              <ul class="lines">
                <li v-for="line in invoices[0].lines" :key="line.label">
                  <span class="truncate">{{ line.label }}</span>
                  <span class="mono">{{ line.quantity }} tokens</span>
                  <span class="mono">{{ line.amount }}</span>
                </li>
              </ul>
            </div>
          </template>
        </section>

        <section v-else-if="section === 'budget'" class="pane">
          <h2 class="pane__title">预算与告警</h2>
          <div class="form">
            <div class="two">
              <LField label="范围">
                <LSelect
                  v-model="budgetForm.scope"
                  :options="[
                    { label: '整个团队', value: 'tenant' },
                    { label: '成员', value: 'member' },
                    { label: '模型', value: 'model' },
                  ]"
                />
              </LField>
              <LField label="对象" name="key" :error="budgetEditor.errors.key" hint="范围为成员或模型时必填">
                <LInput v-model="budgetForm.key" mono placeholder="usr_… 或模型名" />
              </LField>
            </div>
            <div class="two">
              <LField label="月度限额" name="limit_amount" :error="budgetEditor.errors.limit_amount">
                <LInput v-model="budgetForm.limit_amount" mono />
              </LField>
              <LField label="告警阈值 %" name="threshold" :error="budgetEditor.errors.threshold">
                <LInput v-model="budgetForm.threshold" mono />
              </LField>
            </div>
            <LButton size="sm" variant="solid" @click="saveBudget">保存预算</LButton>
          </div>
          <LEmpty v-if="!budgets.length" title="还没有预算" hint="设置限额后，接近或超过都会在本页标出。" compact />
          <LTable label="预算与告警" v-else :columns="budgetColumns" :rows="budgetTableRows as unknown as Record<string, unknown>[]" />
          <p v-if="budgets.some((row) => row.exceeded)" class="hint">
            存在已超预算的对象：超出部分仍会计费，预算只做提醒与审计，不自动停机。
          </p>
        </section>

        <section v-else-if="section === 'analysis'" class="pane">
          <h2 class="pane__title">成本分析</h2>
          <div class="form">
            <div class="two">
              <LField label="窗口（天）" name="window_days" :error="analysisEditor.errors.window_days">
                <LInput v-model="analysisForm.window_days" mono />
              </LField>
              <LField label="备注">
                <LInput v-model="analysisForm.note" placeholder="可选" />
              </LField>
            </div>
            <LButton size="sm" variant="solid" @click="buildAnalysis">生成分析</LButton>
          </div>
          <LEmpty v-if="!latestAnalysis" title="还没有分析快照" hint="生成后可按模型与成员看费用占比。" compact />
          <template v-else>
            <p class="hint">
              最近一次：{{ latestAnalysis.window_days }} 天，合计 {{ latestAnalysis.total_cost }}，
              {{ latestAnalysis.total_tokens }} tokens，生成于 {{ when(latestAnalysis.at) }}
            </p>
            <h3 class="pane__sub">按模型</h3>
            <LTable label="按模型"
              :columns="analysisModelColumns"
              :rows="latestAnalysis.by_model as unknown as Record<string, unknown>[]"
            />
            <h3 class="pane__sub">按成员</h3>
            <LTable label="按成员"
              v-if="latestAnalysis.by_member.length"
              :columns="analysisModelColumns"
              :rows="latestAnalysis.by_member as unknown as Record<string, unknown>[]"
            />
            <LEmpty v-else title="窗口内没有成员用量" compact />
            <p v-if="latestAnalysis.unpriced_models.length" class="hint">
              未定价模型：{{ latestAnalysis.unpriced_models.join('、') }}，其费用按 0 计。
            </p>
          </template>
        </section>

        <section v-else class="pane">
          <h2 class="pane__title">计量与对账</h2>
          <div class="form">
            <div class="two">
              <LField label="计量器名称">
                <LInput v-model="meterForm.name" mono />
              </LField>
              <LField label="维度">
                <LSelect
                  v-model="meterForm.dimension"
                  :options="[
                    { label: 'total_tokens', value: 'total_tokens' },
                    { label: 'prompt_tokens', value: 'prompt_tokens' },
                    { label: 'completion_tokens', value: 'completion_tokens' },
                    { label: 'calls', value: 'calls' },
                  ]"
                />
              </LField>
            </div>
            <LButton size="sm" variant="solid" @click="saveMeter">保存计量器</LButton>
          </div>
          <LEmpty v-if="!meters.length" title="还没有计量器" hint="默认按 total_tokens 计。" compact />
          <LTable label="计量与对账" v-else :columns="meterColumns" :rows="meters as unknown as Record<string, unknown>[]" />

          <h3 class="pane__sub">对账</h3>
          <div v-if="reconcile" class="recon">
            <div class="recon__row">
              <span>原始计量</span><b class="mono">{{ num(reconcile.usage_tokens) }}</b>
            </div>
            <div class="recon__row">
              <span>模型维度分摊</span><b class="mono">{{ num(reconcile.allocation_tokens) }}</b>
            </div>
            <div class="recon__row">
              <span>更正调整</span><b class="mono">{{ num(reconcile.correction_tokens) }}</b>
            </div>
            <div class="recon__row">
              <span>差异</span>
              <b class="mono">
                <LTag :tone="reconcile.balanced ? 'ok' : 'warn'" dense mono>
                  {{ reconcile.difference }}
                </LTag>
              </b>
            </div>
            <p class="hint">{{ reconcile.note }}</p>
          </div>

          <h3 class="pane__sub">追加更正</h3>
          <div class="form">
            <LField label="计量流水 ID" name="usage_id" :error="correctionEditor.errors.usage_id" required>
              <LInput v-model="correctionForm.usage_id" mono placeholder="usg_…" />
            </LField>
            <div class="two">
              <LField label="token 差额" name="delta_tokens" :error="correctionEditor.errors.delta_tokens">
                <LInput v-model="correctionForm.delta_tokens" mono placeholder="100" />
              </LField>
              <LField label="费用差额" name="delta_cost" :error="correctionEditor.errors.delta_cost">
                <LInput v-model="correctionForm.delta_cost" mono placeholder="0.02" />
              </LField>
            </div>
            <LField label="原因" name="reason" :error="correctionEditor.errors.reason" required>
              <LInput v-model="correctionForm.reason" placeholder="上游重试导致重复计量" />
            </LField>
            <LButton size="sm" variant="outline" @click="addCorrection">登记更正</LButton>
            <p class="hint">更正只追加，原始流水不改；对账会把差额算进来。</p>
          </div>
          <LEmpty v-if="!corrections.length" title="还没有更正记录" compact />
          <LTable label="追加更正" v-else :columns="correctionColumns" :rows="corrections as unknown as Record<string, unknown>[]" />
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.pane {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.pane__title {
  margin: 0;
  font-size: var(--fs-md);
  font-weight: 650;
  letter-spacing: var(--ls-tight);
}

.pane__sub {
  margin: var(--sp-3) 0 0;
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--c-text);
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  max-width: 620px;
}

.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-3);
}

.row-actions {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.pane__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
}

.hint {
  margin: 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.alert {
  margin: 0;
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid var(--c-fault);
  background: var(--c-surface-2);
  font-size: var(--fs-sm);
  color: var(--c-fault);
}

.facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--sp-4);
}

.fact {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--sp-4) var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.fact__label {
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
}

.fact__value {
  font-family: var(--f-display);
  font-size: 22px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  letter-spacing: var(--ls-tight);
  color: var(--c-text);
}

.lines {
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--c-line);
}

.lines li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 160px 100px;
  gap: var(--sp-3);
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--c-line);
  font-size: var(--fs-sm);
}

.recon {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  max-width: 420px;
  padding: var(--sp-3);
  border: 1px solid var(--c-line);
}

.recon__row {
  display: flex;
  justify-content: space-between;
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

@media (max-width: 1000px) {
  .two {
    grid-template-columns: 1fr;
  }
}
</style>
