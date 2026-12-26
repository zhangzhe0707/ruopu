<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { t } from '@/lib/t'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import ModelGovernance from '@/components/ModelGovernance.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LSecretText from '@design/ui/LSecretText.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { validateAll } from '@/lib/validate'
import { notify } from '@design/lib/toast'
import { useSession } from '@/stores/session'

interface ModelConfig {
  base_url: string
  model: string
  embedding_model: string
  api_key_env: string
  secret_hint: string
  secret_source: string
  secret_error: string
  enabled: boolean
  updated_at: string | null
  updated_by: string | null
  secret_present: boolean
  effective_channel: { kind: string; model: string; configured?: boolean; reason?: string }
  notes: string[]
}

interface ProbeResult {
  ok?: boolean
  mode?: string
  sample?: string
  reply?: string
  detail?: string
  channel?: { kind: string; model: string }
  usage?: Record<string, number>
}

const session = useSession()

const loading = ref(true)
const saving = ref(false)
const errorText = ref('')
const unknownError = ref(false)
const config = ref<ModelConfig | null>(null)
const form = reactive({
  base_url: '',
  model: '',
  embedding_model: '',
  api_key_env: '',
  enabled: false,
  // 只在填写时提交；留空表示「不改动已存密钥」，避免误清空
  api_key: '',
  clear_api_key: false,
})

const checking = ref(false)
/** 字段级错误：由 validateAll 全量算出，提交前不做实时校验 */
const fieldErrors = reactive<Record<string, string>>({ base_url: '', model: '' })
const probe = ref<ProbeResult | null>(null)
const direct = ref<ProbeResult | null>(null)
const probeError = ref('')
const directError = ref('')

const channelText = computed(() => {
  const channel = config.value?.effective_channel
  if (!channel) return '未知'
  if (channel.kind === 'tenant') return `租户模型 · ${channel.model}`
  if (channel.kind === 'platform') return `平台模型 · ${channel.model}`
  return '桩模型来源'
})

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<ModelConfig>('/admin/model-config')
    config.value = data
    form.base_url = data.base_url
    form.model = data.model
    form.embedding_model = data.embedding_model
    form.api_key_env = data.api_key_env
    form.enabled = data.enabled
    form.api_key = ''
    form.clear_api_key = false
  } catch (err) {
    const flags = flagsFrom(err, '模型配置读取失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function save() {
  const { errors, first } = validateAll(
    { base_url: form.base_url, model: form.model },
    {
      base_url: [{ kind: 'url', label: 'Base URL' }],
      model: [{ kind: 'required', label: '对话模型' }],
    },
  )
  fieldErrors.base_url = errors.base_url || ''
  fieldErrors.model = errors.model || ''
  if (first) {
    // 全量标红后聚焦第一处，用户不用自己找
    await nextTick()
    const target = document.querySelector<HTMLElement>('[aria-invalid="true"]')
    target?.focus()
    return
  }
  saving.value = true
  try {
    const { data } = await client.put<ModelConfig>('/admin/model-config', { ...form })
    config.value = data
    form.api_key = ''
    form.clear_api_key = false
    notify.ok('模型配置已保存')
    probe.value = null
    direct.value = null
  } catch (err) {
    notify.error(apiError(err, '保存失败'))
  } finally {
    saving.value = false
  }
}

/** 并排跑探活与直连：两条路径独立失败，互不影响，便于对照。 */
async function runChecks() {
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
        kicker="MODEL ACCESS"
        title="模型接入"
        description="为这个租户接入自己的 OpenAI 兼容端点。这里只保存密钥所在的环境变量名，服务端从不接收密钥明文。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" :disabled="!session.isAdmin" :loading="saving" @click="save">
            保存配置
          </LButton>
        </template>
        <template #meta>
          <span class="state-cell"><LLamp :state="config?.secret_present ? 'ok' : 'off'" />{{ channelText }}</span>
          <span v-if="config?.updated_at" class="meta">更新 {{ config.updated_at.slice(0, 19).replace('T', ' ') }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="5"
        context="ModelAccess"
        @retry="load"
        @refresh="load"
      />
      <p v-if="!session.isAdmin" class="hint">只有管理员可以修改模型接入配置。</p>
      <template v-if="!loading && !errorText && !unknownError">
        <div class="layout">
          <section class="panel surface">
            <header class="panel__head">
              <LEtchLabel text="租户模型" />
              <h2 class="panel__title">端点与模型</h2>
            </header>
            <div class="form">
              <LField
                label="Base URL"
                hint="OpenAI 兼容端点，例如 https://api.example.com/v1"
                :error="fieldErrors.base_url"
              >
                <LInput v-model="form.base_url" :disabled="!session.isAdmin" placeholder="https://…/v1" mono />
              </LField>
              <div class="two">
                <LField label="对话模型" :error="fieldErrors.model">
                  <LInput v-model="form.model" :disabled="!session.isAdmin" placeholder="acme-chat" mono />
                </LField>
                <LField label="嵌入模型" hint="留空则知识库回落到关键词检索">
                  <LInput v-model="form.embedding_model" :disabled="!session.isAdmin" placeholder="acme-embed" mono />
                </LField>
              </div>
              <LField
                label="密钥"
                hint="填写后服务端加密保存，保存即生效；留空表示不改动已存的密钥"
              >
                <LInput
                  v-model="form.api_key"
                  type="password"
                  :disabled="!session.isAdmin"
                  placeholder="••••••••（留空不修改）"
                  mono
                />
              </LField>
              <LField label="或：密钥环境变量名（兼容旧部署）" hint="只在不想把密钥存库时使用，例如 ACME_LLM_KEY">
                <LInput v-model="form.api_key_env" :disabled="!session.isAdmin" placeholder="ACME_LLM_KEY" mono />
              </LField>
              <div v-if="session.isAdmin" class="switch-row">
                <LSwitch v-model="form.clear_api_key" label="清除已保存的密钥" />
              </div>
              <div class="switch-row">
                <LSwitch v-model="form.enabled" :disabled="!session.isAdmin" label="启用租户模型覆盖" />
                <span class="state-cell">
                  <LLamp :state="config?.secret_present ? 'ok' : 'warn'" />
                  <template v-if="config?.secret_source === 'encrypted'">
                    密钥已加密保存
                    <!-- 只展示后四位提示串；明文从不回传，因此不可「显示」 -->
                    <LSecretText :hint="config?.secret_hint" :label="t('admin.secretSaved')" />
                  </template>
                  <template v-else-if="config?.secret_source === 'env'">
                    读取环境变量 {{ config?.api_key_env }}
                  </template>
                  <template v-else-if="config?.secret_source === 'unreadable'">
                    密钥无法解密，请重新录入
                  </template>
                  <template v-else>密钥尚未配置</template>
                </span>
              </div>
            </div>
          </section>

          <div class="stack">
            <section class="panel surface">
              <header class="panel__head">
                <LEtchLabel text="连通性对照" />
                <h2 class="panel__title">探活与直连并排看</h2>
              </header>
              <p class="hint">
                探活走平台模型网关（Agent 内核使用的路径）；直连绕过网关直接打上游，仅用于判断「是网关问题还是上游问题」。
              </p>
              <LButton variant="solid" size="sm" :loading="checking" @click="runChecks">运行探活与直连</LButton>

              <div class="compare">
              <article class="probe">
                <header>
                  <LEtchLabel text="探活 · gateway" />
                  <span v-if="probe" class="state-cell">
                    <LLamp :state="probe.mode === 'live' ? 'ok' : 'warn'" />
                    {{ probe.mode === 'live' ? '真实模型' : '桩模型来源' }}
                  </span>
                </header>
                <p v-if="probeError" class="probe__error" role="alert">{{ probeError }}</p>
                <template v-else-if="probe">
                  <p class="probe__sample">{{ probe.sample || '（空响应）' }}</p>
                  <p class="probe__meta">
                    模型来源 {{ probe.channel?.kind }} · {{ probe.channel?.model }}
                    <template v-if="probe.usage?.total_tokens"> · {{ probe.usage.total_tokens }} tokens</template>
                  </p>
                  <p v-if="probe.detail" class="probe__meta">{{ probe.detail }}</p>
                </template>
                <p v-else class="probe__empty">尚未运行</p>
              </article>

              <article class="probe">
                <header>
                  <LEtchLabel text="直连 · direct" />
                  <span class="state-cell">
                    <LLamp :state="directError ? 'fault' : direct ? 'ok' : 'off'" />
                    非 Agent 内核路径
                  </span>
                </header>
                <p v-if="directError" class="probe__error" role="alert">{{ directError }}</p>
                <template v-else-if="direct">
                  <p class="probe__sample">{{ direct.reply || '（空响应）' }}</p>
                  <p class="probe__meta">模型 {{ direct.channel?.model }}（平台默认上游）</p>
                </template>
                <p v-else class="probe__empty">尚未运行</p>
              </article>
              </div>
            </section>

            <section class="panel surface">
              <header class="panel__head">
                <LEtchLabel text="凭据说明" />
                <h2 class="panel__title">密钥怎么存</h2>
              </header>
              <p v-if="config?.secret_source === 'unreadable'" class="notice">
                {{ config?.secret_error }}
              </p>
              <p class="notice">
                密钥明文不会落库、不会回显、不会进日志；库里只存密文与末四位掩码。
                没有可用密钥时会回落到平台默认或桩模型来源，左侧探活会如实显示当前实际生效的渠道。
              </p>
              <p v-if="config?.notes?.length" class="notes">
                <span v-for="note in config.notes" :key="note">· {{ note }}</span>
              </p>
            </section>
          </div>
        </div>

        <LEmpty
          v-if="!config"
          compact
          title="还没有读取到模型配置"
          hint="点击刷新重试，或检查后端是否可达。"
        />
      </template>

      <ModelGovernance :is-admin="session.isAdmin" />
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
  color: var(--c-text);
}

.hint {
  margin-bottom: var(--sp-4);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.layout {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  gap: var(--sp-4);
  align-items: start;
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.panel {
  padding: var(--sp-6);
}

.panel__head {
  margin-bottom: var(--sp-5);
}

.panel__title {
  margin-top: 4px;
  font-family: var(--f-display);
  font-size: var(--fs-md);
  font-weight: 650;
  letter-spacing: var(--ls-tight);
  color: var(--c-text);
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

.switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
}

.notice {
  padding: var(--sp-3) var(--sp-4);
  border-left: 2px solid var(--c-warn);
  border-radius: var(--r-1);
  background: var(--c-warn-wash);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.notes {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.compare {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-3);
  margin-top: var(--sp-4);
}

.probe {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.probe header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.probe__sample {
  font-size: var(--fs-sm);
  color: var(--c-text);
  line-height: var(--lh-snug);
  white-space: pre-wrap;
  word-break: break-word;
}

.probe__meta {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.probe__error {
  font-size: var(--fs-meta);
  color: var(--c-fault);
}

.probe__empty {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

@media (max-width: 1200px) {
  .layout,
  .compare {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
