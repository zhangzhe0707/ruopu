<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LLamp from '@design/ui/LLamp.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'

interface ChannelInfo {
  kind: string
  model: string
  configured?: boolean
  reason?: string
  base_url?: string
}

interface Diagnostics {
  channel: ChannelInfo
  note: string
  runtime_endpoint?: { source: string; is_dedicated: boolean; dedicated_configured: boolean; note: string }
  runtime_health?: { reachable: boolean; detail: string; endpoint: { source: string; note: string } }
  direct_channel: { available: boolean; note: string }
}

interface ProbeResult {
  ok?: boolean
  mode?: string
  sample?: string
  reply?: string
  detail?: string
  channel?: ChannelInfo
  usage?: Record<string, number>
}

const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const info = ref<Diagnostics | null>(null)
const probe = ref<ProbeResult | null>(null)
const direct = ref<ProbeResult | null>(null)
const checking = ref(false)
const probeError = ref('')
const directError = ref('')

const channelLabel = computed(() => {
  const channel = info.value?.channel
  if (!channel) return '未知'
  if (channel.kind === 'tenant') return '租户模型'
  if (channel.kind === 'platform') return '平台模型'
  if (channel.kind === 'dsh') return 'DSH 内核'
  return '桩模型来源'
})

/** 实际使用的运行时地址来源：共享池 / 专属实例 / 标记独享但回落共享池。 */
const endpointLabel = computed(() => {
  const source = info.value?.runtime_endpoint?.source
  if (source === 'dedicated') return '专属实例'
  if (source === 'fallback') return '标记独享 · 实际共享池'
  return '共享池'
})

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<Diagnostics>('/diagnostics/model')
    info.value = data
  } catch (err) {
    const flags = flagsFrom(err, '模型来源信息读取失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function run() {
  checking.value = true
  probeError.value = ''
  directError.value = ''
  const [probeRes, directRes] = await Promise.allSettled([
    client.post<ProbeResult>('/diagnostics/model/probe'),
    client.post<ProbeResult>('/diagnostics/model/direct', { messages: [{ role: 'user', content: 'ping' }] }),
  ])
  if (probeRes.status === 'fulfilled') probe.value = probeRes.value.data
  else probeError.value = apiError(probeRes.reason, '探活失败')
  if (directRes.status === 'fulfilled') direct.value = directRes.value.data
  else directError.value = apiError(directRes.reason, '直连失败')
  checking.value = false
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="CONNECTION"
        title="连接诊断"
        description="看清当前实际使用的模型来源，并区分平台链路与上游端点两类问题。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" :loading="checking" @click="run">运行诊断</LButton>
        </template>
        <template #meta>
          <span class="state-cell">
            <LLamp :state="info?.channel.kind === 'stub' ? 'warn' : 'ok'" />
            {{ channelLabel }}
          </span>
          <span v-if="info" class="meta">{{ info.channel.model }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="4"
        context="Diagnostics"
        @retry="load"
        @refresh="load"
      />

      <template v-else-if="info">
        <section class="cards">
          <article class="card surface">
            <LEtchLabel text="当前渠道" />
            <p class="card__value state-cell">
              <LLamp :state="info.channel.kind === 'stub' ? 'warn' : 'ok'" size="lg" />
              {{ channelLabel }} · {{ info.channel.model }}
            </p>
            <p class="card__hint">
              {{ info.channel.kind === 'stub'
                ? info.channel.reason || '未配置上游模型，回复由桩生成'
                : '该渠道由模型网关按「租户覆盖 → 平台默认」解析' }}
            </p>
          </article>

          <article class="card surface">
            <LEtchLabel text="直连诊断模型来源" />
            <p class="card__value state-cell">
              <LLamp :state="info.direct_channel.available ? 'ok' : 'off'" size="lg" />
              {{ info.direct_channel.available ? '可用' : '不可用' }}
            </p>
            <p class="card__hint">{{ info.direct_channel.note }}</p>
          </article>

          <article class="card surface">
            <LEtchLabel text="运行时地址来源" />
            <p class="card__value state-cell">
              <LLamp :state="info.runtime_endpoint?.source === 'fallback' ? 'warn' : 'ok'" size="lg" />
              {{ endpointLabel }}
            </p>
            <p class="card__hint">
              {{ info.runtime_endpoint?.note
                || '按租户解析：标记独享且已配置专属地址时使用专属实例，否则使用共享池。' }}
            </p>
          </article>

          <article class="card surface">
            <LEtchLabel text="说明" />
            <p class="card__hint">{{ info.note }}</p>
          </article>
        </section>

        <section class="results">
          <article class="result surface">
            <header class="result__head">
              <div>
                <LEtchLabel text="探活 · gateway" />
                <h2 class="result__title">平台模型网关</h2>
              </div>
              <span v-if="probe" class="state-cell">
                <LLamp :state="probe.mode === 'live' ? 'ok' : 'warn'" />
                {{ probe.mode === 'live' ? '真实模型' : '桩模型来源' }}
              </span>
            </header>
            <p v-if="probeError" class="result__error" role="alert">{{ probeError }}</p>
            <template v-else-if="probe">
              <p class="result__sample">{{ probe.sample || '（空响应）' }}</p>
              <p class="result__meta">
                模型来源 {{ probe.channel?.kind }} · {{ probe.channel?.model }}
                <template v-if="probe.usage?.total_tokens"> · {{ probe.usage.total_tokens }} tokens</template>
              </p>
              <p v-if="probe.detail" class="result__meta">{{ probe.detail }}</p>
            </template>
            <p v-else class="result__empty">点击「运行诊断」执行一次最小调用。</p>
          </article>

          <article class="result surface">
            <header class="result__head">
              <div>
                <LEtchLabel text="直连 · direct" />
                <h2 class="result__title">上游端点直连</h2>
              </div>
              <span class="state-cell"><LLamp :state="directError ? 'fault' : direct ? 'ok' : 'off'" />非 Agent 内核路径</span>
            </header>
            <p v-if="directError" class="result__error" role="alert">{{ directError }}</p>
            <template v-else-if="direct">
              <p class="result__sample">{{ direct.reply || '（空响应）' }}</p>
              <p class="result__meta">模型 {{ direct.channel?.model }}（平台默认上游，不计入配额）</p>
            </template>
            <p v-else class="result__empty">直连模型来源可用时，可与左侧结果对照定位问题来源。</p>
          </article>
        </section>
      </template>

      <LEmpty
        v-else
        title="没有读到模型来源信息"
        hint="点击刷新重试；如果持续失败，请检查后端是否可达或当前账号是否已过期。"
      />
    </div>
  </div>
</template>

<style scoped>
.alert {
  margin-bottom: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  font-size: var(--fs-meta);
}

.cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-4);
  margin-bottom: var(--sp-4);
}

.card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-5);
}

.card__value {
  font-size: var(--fs-lead);
  color: var(--c-text);
}

.card__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.results {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

.result {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-5);
}

.result__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.result__title {
  margin-top: var(--sp-2);
  font-family: var(--f-display);
  font-size: var(--fs-title);
  color: var(--c-text);
}

.result__sample {
  font-size: var(--fs-sm);
  line-height: var(--lh-snug);
  color: var(--c-text);
  white-space: pre-wrap;
  word-break: break-word;
}

.result__meta {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.result__error {
  font-size: var(--fs-sm);
  color: var(--c-fault);
}

.result__empty {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

@media (max-width: 1200px) {
  .cards,
  .results {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
