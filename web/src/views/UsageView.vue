<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { t } from '@/lib/t'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LProgress from '@design/ui/LProgress.vue'
import LSelect from '@design/ui/LSelect.vue'
import LTable from '@design/ui/LTable.vue'
import LTabs from '@design/ui/LTabs.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import LStat from '@design/ui/LStat.vue'
import LTrendChart from '@design/ui/LTrendChart.vue'
import type { TrendPoint } from '@design/lib/trend'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { bytes, num, pct } from '@/lib/format'
import { notify } from '@design/lib/toast'

interface UsageSummary {
  period: string
  tokens_used: number
  tokens_limit: number
  requests: number
  rpm_limit: number
  agents: { key: string; tokens: number }[]
}

interface CostRow {
  model: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  calls: number
  cost: number
  priced: boolean
  price_source?: 'tenant' | 'platform_default' | 'missing'
}

interface CostSummary {
  currency: string
  total_cost: number
  by_model: CostRow[]
  unpriced_models: string[]
}

interface PriceRow {
  model: string
  input_price_per_1k: number
  output_price_per_1k: number
  currency: string
  source?: 'tenant' | 'platform_default'
}

interface MemberQuota {
  user_id: string
  monthly_token_limit: number
  used_tokens: number
  note: string
}

interface Member {
  id: string
  email: string
  display_name: string
  role: string
}

const tab = ref('overview')
const usage = ref<UsageSummary | null>(null)
const cost = ref<CostSummary | null>(null)
const prices = ref<PriceRow[]>([])
const quotas = ref<MemberQuota[]>([])
const members = ref<Member[]>([])
/** 近 24 小时的运行曲线：数据来自工作台同一份 run_band，不新增接口 */
const trend = ref<TrendPoint[]>([])
const priceEditor = useForm()
const quotaEditor = useForm()
const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)

const priceOpen = ref(false)
const quotaOpen = ref(false)

const priceForm = reactive({ model: '', input: '', output: '', currency: 'CNY' })
const quotaForm = reactive({ user_id: '', monthly_token_limit: '100000', note: '' })

const currencyOptions = [
  { label: 'CNY', value: 'CNY' },
  { label: 'USD', value: 'USD' },
]

const memberOptions = computed(() =>
  members.value.map((item) => ({
    label: `${item.display_name || item.email}（${item.role}）`,
    value: item.id,
    hint: item.email,
  })),
)

const quotaColumns = [
  { key: 'user_id', title: '成员', width: '220px', mono: true },
  { key: 'monthly_token_limit', title: '月额度', width: '110px', align: 'right' as const, mono: true },
  { key: 'used_tokens', title: '已用', width: '100px', align: 'right' as const, mono: true },
  { key: 'note', title: '备注' },
]

const priceColumns = [
  { key: 'model', title: '模型', mono: true },
  { key: 'input_price_per_1k', title: '输入 / 1K', width: '120px', align: 'right' as const, mono: true },
  { key: 'output_price_per_1k', title: '输出 / 1K', width: '120px', align: 'right' as const, mono: true },
  { key: 'currency', title: '币种', width: '72px', mono: true },
  { key: 'source', title: t('usage.price.source'), width: '96px' },
]

const costColumns = [
  { key: 'model', title: '模型', mono: true },
  { key: 'calls', title: '调用', width: '76px', align: 'right' as const, mono: true },
  { key: 'prompt_tokens', title: '输入 tokens', width: '120px', align: 'right' as const, mono: true },
  { key: 'completion_tokens', title: '输出 tokens', width: '120px', align: 'right' as const, mono: true },
  { key: 'cost', title: '成本', width: '104px', align: 'right' as const, mono: true },
]

const usagePct = computed(() => {
  if (!usage.value || !usage.value.tokens_limit) return 0
  return Math.min(100, Math.round((usage.value.tokens_used / usage.value.tokens_limit) * 100))
})

function memberLabel(userId: string): string {
  const found = members.value.find((item) => item.id === userId)
  return found ? found.display_name || found.email : userId
}

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [usageRes, costRes, priceRes, quotaRes, memberRes] = await Promise.all([
      client.get<UsageSummary>('/usage/summary'),
      client.get<CostSummary>('/billing/summary'),
      client.get<PriceRow[]>('/billing/prices'),
      client.get<MemberQuota[]>('/billing/member-quotas'),
      client.get<Member[]>('/admin/members'),
    ])
    usage.value = usageRes.data
    cost.value = costRes.data
    prices.value = priceRes.data
    quotas.value = quotaRes.data
    members.value = memberRes.data
    // 曲线是辅助信息，失败不影响主表：单独一次请求、单独 catch
    client
      .get<{ run_band: { bucket_start: string; runs: number }[] }>('/workspace/overview')
      .then(({ data }) => {
        trend.value = (data.run_band || []).map((bucket) => ({
          x: bucket.bucket_start.slice(11, 16),
          y: bucket.runs,
        }))
      })
      .catch(() => {
        trend.value = []
      })
  } catch (err) {
    const flags = flagsFrom(err, '用量数据加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function savePrice() {
  if (
    !priceEditor.check(priceForm, {
      // 之前空模型会静默记成 ruopu-stub，等于把真实模型的费用记到桩上
      model: [{ kind: 'required', label: '模型' }, { kind: 'length', max: 120 }],
      input: [{ kind: 'required', label: t('usage.price.input') }, { kind: 'number', min: 0, message: t('form.inputPrice') }],
      output: [{ kind: 'required', label: t('usage.price.output') }, { kind: 'number', min: 0, message: t('form.outputPrice') }],
    })
  ) {
    return
  }
  try {
    await client.post('/billing/prices', {
      model: priceForm.model.trim(),
      input_price_per_1k: Number(priceForm.input) || 0,
      output_price_per_1k: Number(priceForm.output) || 0,
      currency: priceForm.currency,
    })
    notify.ok('单价已保存')
    priceEditor.clear()
    priceOpen.value = false
    await load()
  } catch (err) {
    if (!priceEditor.accept(err)) notify.error(apiError(err, '保存失败'))
  }
}

function openPrice(model = '') {
  priceEditor.clear()
  priceForm.model = model || cost.value?.unpriced_models[0] || ''
  priceForm.input = ''
  priceForm.output = ''
  priceForm.currency = cost.value?.currency || 'CNY'
  priceOpen.value = true
}

function priceSourceLabel(source?: string): string {
  if (source === 'tenant') return t('usage.price.sourceTenant')
  if (source === 'platform_default') return t('usage.price.sourcePlatform')
  return t('usage.unpriced')
}

async function saveQuota() {
  if (
    !quotaEditor.check(quotaForm, {
      user_id: [{ kind: 'required', label: '成员' }],
      monthly_token_limit: [{ kind: 'number', min: 0, integer: true, message: t('form.quotaInt') }],
      note: [{ kind: 'length', max: 200 }],
    })
  ) {
    return
  }
  try {
    await client.patch('/billing/member-quotas', {
      user_id: quotaForm.user_id,
      monthly_token_limit: Number(quotaForm.monthly_token_limit) || 0,
      note: quotaForm.note,
    })
    notify.ok('额度已保存')
    quotaEditor.clear()
    quotaOpen.value = false
    await load()
  } catch (err) {
    if (!quotaEditor.accept(err)) notify.error(apiError(err, '保存失败'))
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="COST"
        title="用量与费用"
        description="消耗按模型汇总，登记单价后折算费用；成员额度用尽时会直接拒绝请求。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="outline" @click="openPrice()">设置单价</LButton>
          <LButton size="sm" variant="solid" @click="quotaOpen = true">设置成员额度</LButton>
        </template>
        <template #meta>
          <span v-if="usage" class="meta">周期 {{ usage.period }}</span>
          <span v-if="usage" class="meta">请求 {{ num(usage.requests) }}</span>
          <span v-if="cost" class="meta">成本 {{ cost.total_cost }} {{ cost.currency }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="用量与费用"
        @retry="load"
        @refresh="load"
      />

      <section v-if="usage" class="grid">
        <LStat label="本月 tokens" :value="num(usage.tokens_used)" :hint="usage.tokens_limit ? `额度 ${num(usage.tokens_limit)}` : '未设额度'" tone="accent" />
        <LStat label="请求次数" :value="num(usage.requests)" unit="次" :hint="usage.rpm_limit ? `限速 ${usage.rpm_limit}/分钟` : '未限速'" />
        <LStat label="成本折算" :value="cost ? `${cost.total_cost}` : '—'" :unit="cost?.currency" tone="neutral" />
        <LStat
          label="额度使用率"
          :value="usage.tokens_limit ? `${usagePct}%` : '不限'"
          :hint="usage.tokens_limit ? pct(usage.tokens_used, usage.tokens_limit) : ''"
          :tone="usagePct >= 90 ? 'danger' : usagePct >= 70 ? 'warn' : 'neutral'"
        />
      </section>

      <div v-if="usage" class="bar">
        <LProgress
          :value="usage.tokens_used"
          :max="usage.tokens_limit || Math.max(usage.tokens_used, 1)"
          :tone="usagePct >= 90 ? 'danger' : 'accent'"
          show-value
        />
      </div>

      <section v-if="trend.length" class="trend">
        <LTrendChart :points="trend" :label="t('usage.trend')" unit=" 次" />
      </section>

      <LTabs
        v-model="tab"
        :items="[
          { key: 'overview', label: '按模型' },
          { key: 'agents', label: '按 Agent' },
          { key: 'quotas', label: '成员额度', hint: String(quotas.length) },
          { key: 'prices', label: '单价', hint: String(prices.length) },
        ]"
      >
        <template #overview>
          <p v-if="cost?.unpriced_models.length" class="warn-note">
            {{ cost.unpriced_models.join('、') }} 未登记单价，成本记 0。
            <LButton size="sm" variant="outline" @click="openPrice(cost.unpriced_models[0])">
              {{ t('usage.price.enter') }}
            </LButton>
          </p>
          <LTable label="按模型用量"
            :columns="costColumns"
            :rows="(cost?.by_model || []) as unknown as Record<string, unknown>[]"
            :loading="loading"
            empty="还没有调用记录。"
          >
            <template #cell-model="{ row }">
              <span class="is-mono">{{ (row as unknown as CostRow).model }}</span>
              <span v-if="!(row as unknown as CostRow).priced" class="state-cell">
                <LLamp state="warn" />
                未定价
              </span>
              <span v-else-if="(row as unknown as CostRow).price_source === 'platform_default'" class="state-cell">
                <LLamp state="ok" />
                {{ t('usage.price.sourcePlatform') }}
              </span>
            </template>
            <template #cell-cost="{ row }">
              {{ (row as unknown as CostRow).cost }} {{ cost?.currency }}
            </template>
          </LTable>
        </template>

        <template #agents>
          <LEmpty v-if="!usage?.agents.length" compact title="还没有按 Agent 的用量" />
          <ul v-else class="agents">
            <li v-for="agent in usage.agents" :key="agent.key" class="agents__row">
              <span class="agents__key is-mono">{{ agent.key }}</span>
              <LProgress :value="agent.tokens" :max="Math.max(usage.tokens_used, 1)" />
              <span class="agents__num is-mono">{{ num(agent.tokens) }}</span>
            </li>
          </ul>
        </template>

        <template #quotas>
          <LTable label="成员额度"
            :columns="quotaColumns"
            :rows="quotas as unknown as Record<string, unknown>[]"
            :loading="loading"
            empty="还没有单独设置成员额度。"
          >
            <template #cell-user_id="{ row }">
              {{ memberLabel((row as unknown as MemberQuota).user_id) }}
            </template>
            <template #cell-monthly_token_limit="{ row }">
              {{ num((row as unknown as MemberQuota).monthly_token_limit) }}
            </template>
            <template #cell-used_tokens="{ row }">
              {{ num((row as unknown as MemberQuota).used_tokens) }}
            </template>
          </LTable>
        </template>

        <template #prices>
          <LTable label="模型单价"
            :columns="priceColumns"
            :rows="prices as unknown as Record<string, unknown>[]"
            :loading="loading"
            empty="还没有登记模型单价。"
          >
            <template #cell-source="{ row }">
              {{ priceSourceLabel((row as unknown as PriceRow).source) }}
            </template>
          </LTable>
        </template>
      </LTabs>
    </div>

    <LDialog v-model="priceOpen" title="设置模型单价" description="用于把 token 折算为金额；未登记单价的模型成本记 0。">
      <div class="stack">
        <LField
          label="模型"
          name="model"
          :error="priceEditor.errors.model"
          required
          hint="与调用记录中的 provider_model 一致"
        >
          <LInput v-model="priceForm.model" mono :placeholder="t('usage.price.modelPlaceholder')" />
        </LField>
        <div class="two">
          <LField label="输入价 / 1K tokens" name="input" :error="priceEditor.errors.input" required>
            <LInput v-model="priceForm.input" mono placeholder="0.002" />
          </LField>
          <LField label="输出价 / 1K tokens" name="output" :error="priceEditor.errors.output" required>
            <LInput v-model="priceForm.output" mono placeholder="0.008" />
          </LField>
        </div>
        <LField label="币种">
          <LSelect v-model="priceForm.currency" :options="currencyOptions" />
        </LField>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="priceOpen = false">取消</LButton>
        <LButton variant="solid" @click="savePrice">保存</LButton>
      </template>
    </LDialog>

    <LDialog v-model="quotaOpen" title="设置成员额度" description="成员额度优先于租户额度；超出后模型网关返回 429。">
      <div class="stack">
        <LField label="成员" name="user_id" :error="quotaEditor.errors.user_id" required>
          <LSelect v-model="quotaForm.user_id" :options="memberOptions" placeholder="选择成员" />
        </LField>
        <LField
          label="月额度 tokens"
          name="monthly_token_limit"
          :error="quotaEditor.errors.monthly_token_limit"
        >
          <LInput v-model="quotaForm.monthly_token_limit" mono />
        </LField>
        <LField label="备注" name="note" :error="quotaEditor.errors.note">
          <LInput v-model="quotaForm.note" placeholder="例如：试点小组" />
        </LField>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="quotaOpen = false">取消</LButton>
        <LButton variant="solid" @click="saveQuota">保存</LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
.alert {
  padding: var(--sp-3) var(--sp-4);
  margin-bottom: var(--sp-4);
  border: 1px solid var(--c-danger);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  color: var(--c-danger);
  font-size: var(--fs-meta);
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(168px, 1fr));
  gap: var(--sp-4);
}

.bar {
  margin: var(--sp-4) 0 var(--sp-5);
}

.trend {
  margin-bottom: var(--sp-5);
}

.warn-note {
  margin-bottom: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-warn);
}

.agents {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.agents__row {
  display: grid;
  grid-template-columns: 180px 1fr 96px;
  gap: var(--sp-4);
  align-items: center;
}

.agents__key {
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.agents__num {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  text-align: right;
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

/* ---------- 深色科技主题适配 ---------- */
.bar,
.agents__row,
.warn-note {
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
}
</style>
