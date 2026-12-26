<script setup lang="ts">
/** 模型治理面板：目录、凭据、路由回退链与熔断状态。 */
import { computed, onMounted, reactive, ref } from 'vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import { apiError, client } from '@/api/client'
import { notify } from '@design/lib/toast'

const props = withDefaults(defineProps<{ isAdmin?: boolean }>(), { isAdmin: false })

interface CatalogRow {
  model_id: string
  provider: string
  label: string
  context_window: number
  status: string
}

interface CredentialRow {
  provider: string
  env_var: string
  present: boolean
  last_rotated_at: string | null
}

interface RouteRow {
  capability: string
  chain: string[]
  enabled: boolean
}

interface BreakerRow {
  model_id: string
  state: string
  failures: number
  last_error: string
}

const loading = ref(true)
const errorText = ref('')
const catalog = ref<CatalogRow[]>([])
const credentials = ref<CredentialRow[]>([])
const routes = ref<RouteRow[]>([])
const breakers = ref<BreakerRow[]>([])

const modelOpen = ref(false)
const credOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const modelForm = reactive({ model_id: '', provider: '', label: '', context_window: '32000' })
const credForm = reactive({ provider: '', env_var: '', note: '' })
const routeDraft = reactive<Record<string, string>>({})

const hasModels = computed(() => catalog.value.length > 0)

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [models, creds, routeRes, breakerRes] = await Promise.all([
      client.get<CatalogRow[]>('/admin/models'),
      client.get<CredentialRow[]>('/admin/model-credentials').catch(() => ({ data: [] })),
      client.get<RouteRow[]>('/admin/model-routes'),
      client.get<{ breakers: BreakerRow[] }>('/diagnostics/model/breakers'),
    ])
    catalog.value = models.data
    credentials.value = creds.data
    routes.value = routeRes.data
    breakers.value = breakerRes.data.breakers ?? []
    for (const route of routes.value) routeDraft[route.capability] = route.chain.join(',')
  } catch (error) {
    errorText.value = apiError(error, '读取治理数据失败')
  } finally {
    loading.value = false
  }
}

async function addModel() {
  saving.value = true
  formError.value = ''
  try {
    await client.put('/admin/models', {
      model_id: modelForm.model_id.trim(),
      provider: modelForm.provider.trim(),
      label: modelForm.label.trim() || modelForm.model_id.trim(),
      context_window: Number(modelForm.context_window) || 0,
    })
    modelOpen.value = false
    notify.ok('模型已登记')
    Object.assign(modelForm, { model_id: '', provider: '', label: '', context_window: '32000' })
    await load()
  } catch (error) {
    formError.value = apiError(error, '登记失败')
  } finally {
    saving.value = false
  }
}

async function rotate() {
  saving.value = true
  formError.value = ''
  try {
    await client.post('/admin/model-credentials', {
      provider: credForm.provider.trim(),
      env_var: credForm.env_var.trim(),
      note: credForm.note,
    })
    credOpen.value = false
    notify.ok('凭据指向已更新；是否可用取决于该环境变量是否存在')
    Object.assign(credForm, { provider: '', env_var: '', note: '' })
    await load()
  } catch (error) {
    formError.value = apiError(error, '更新失败')
  } finally {
    saving.value = false
  }
}

async function saveRoute(capability: string) {
  const chain = (routeDraft[capability] || '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
  try {
    await client.put('/admin/model-routes', { capability, chain, enabled: true })
    notify.ok('回退链已保存')
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存失败'))
  }
}

async function reset(modelId: string) {
  try {
    await client.post(`/diagnostics/model/breakers/${modelId}/reset`)
    notify.ok('熔断已复位')
    await load()
  } catch (error) {
    notify.error(apiError(error, '复位失败'))
  }
}

onMounted(load)
</script>

<template>
  <section class="gov">
    <header class="gov__head">
      <h2>模型治理</h2>
      <span class="sub">目录、凭据指向、回退链与熔断；密钥只以环境变量名登记</span>
      <div class="gov__acts">
        <LButton v-if="props.isAdmin" size="sm" variant="outline" @click="modelOpen = true">登记模型</LButton>
        <LButton v-if="props.isAdmin" size="sm" variant="outline" @click="credOpen = true">更新凭据指向</LButton>
        <LButton size="sm" variant="ghost" :loading="loading" @click="load">刷新</LButton>
      </div>
    </header>

    <p v-if="errorText" class="alert" role="alert">{{ errorText }}</p>
    <LSkeleton v-if="loading" :rows="3" />
    <LEmpty v-else-if="!hasModels" title="还没有登记模型" hint="先登记一个模型，才能配置回退链与评测。" />

    <template v-else>
      <div class="block">
        <p class="block__title">模型目录</p>
        <table>
          <thead><tr><th scope="col">模型</th><th scope="col">提供方</th><th scope="col">上下文</th><th scope="col">状态</th></tr></thead>
          <tbody>
            <tr v-for="row in catalog" :key="row.model_id">
              <td class="mono">{{ row.model_id }}</td>
              <td>{{ row.provider || '—' }}</td>
              <td>{{ row.context_window || '—' }}</td>
              <td>{{ row.status === 'active' ? '启用' : '停用' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="block">
        <p class="block__title">凭据指向</p>
        <p v-if="credentials.length === 0" class="sub">还没有登记凭据指向。</p>
        <table v-else>
          <thead><tr><th scope="col">提供方</th><th scope="col">环境变量</th><th scope="col">环境里是否存在</th></tr></thead>
          <tbody>
            <tr v-for="row in credentials" :key="row.provider">
              <td>{{ row.provider }}</td>
              <td class="mono">{{ row.env_var }}</td>
              <td>{{ row.present ? '已配置' : '未配置' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="block">
        <p class="block__title">回退链</p>
        <div v-for="row in routes" :key="row.capability" class="route">
          <span class="mono">{{ row.capability }}</span>
          <LInput
            v-model="routeDraft[row.capability]"
            :aria-label="`能力 ${row.capability} 的模型回退链`"
            placeholder="model-a, model-b"
          />
          <LButton v-if="props.isAdmin" size="sm" variant="plain" @click="saveRoute(row.capability)">保存</LButton>
        </div>
        <div v-if="props.isAdmin" class="route">
          <span class="mono">default</span>
          <LInput
            v-model="routeDraft.default"
            aria-label="默认模型回退链"
            placeholder="按优先级填写模型标识，逗号分隔"
          />
          <LButton size="sm" variant="plain" @click="saveRoute('default')">保存</LButton>
        </div>
      </div>

      <div class="block">
        <p class="block__title">熔断状态</p>
        <p v-if="breakers.length === 0" class="sub">还没有失败记录。</p>
        <ul v-else class="breakers">
          <li v-for="row in breakers" :key="row.model_id">
            <span class="mono">{{ row.model_id }}</span>
            <span class="state-cell">
              <i :class="['dot', row.state]" aria-hidden="true" />
              {{ row.state }}
            </span>
            <span class="sub">连续失败 {{ row.failures }} 次{{ row.last_error ? ` · ${row.last_error}` : '' }}</span>
            <LButton v-if="props.isAdmin && row.state !== 'closed'" size="sm" variant="plain" @click="reset(row.model_id)">复位</LButton>
          </li>
        </ul>
      </div>
    </template>

    <LDialog v-model="modelOpen" title="登记模型" :width="480">
      <p v-if="formError" class="alert" role="alert">{{ formError }}</p>
      <LField label="模型标识">
        <LInput v-model="modelForm.model_id" placeholder="ruopu-default" mono />
      </LField>
      <div class="two">
        <LField label="提供方">
          <LInput v-model="modelForm.provider" placeholder="openai" />
        </LField>
        <LField label="上下文窗口">
          <LInput v-model="modelForm.context_window" mono />
        </LField>
      </div>
      <LField label="显示名">
        <LInput v-model="modelForm.label" placeholder="可留空" />
      </LField>
      <template #footer>
        <LButton size="sm" variant="plain" @click="modelOpen = false">取消</LButton>
        <LButton size="sm" variant="solid" :loading="saving" @click="addModel">登记</LButton>
      </template>
    </LDialog>

    <LDialog v-model="credOpen" title="更新凭据指向" :width="460">
      <p v-if="formError" class="alert" role="alert">{{ formError }}</p>
      <p class="sub">只登记密钥所在的环境变量名，平台不接收也不保存明文密钥。</p>
      <LField label="提供方">
        <LInput v-model="credForm.provider" placeholder="openai" />
      </LField>
      <LField label="环境变量名">
        <LInput v-model="credForm.env_var" placeholder="OPENAI_API_KEY" mono />
      </LField>
      <LField label="备注">
        <LInput v-model="credForm.note" placeholder="可选" />
      </LField>
      <template #footer>
        <LButton size="sm" variant="plain" @click="credOpen = false">取消</LButton>
        <LButton size="sm" variant="solid" :loading="saving" @click="rotate">保存</LButton>
      </template>
    </LDialog>
  </section>
</template>

<style scoped>
.gov {
  margin-top: var(--sp-6);
  padding: var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.gov__head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  margin-bottom: var(--sp-3);
  flex-wrap: wrap;
}

.gov__head h2 {
  margin: 0;
  font-size: var(--fs-body);
}

.gov__acts {
  margin-left: auto;
  display: flex;
  gap: var(--sp-2);
}

.sub {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.block {
  margin-top: var(--sp-4);
}

.block__title {
  margin: 0 0 var(--sp-2);
  font-size: var(--fs-meta);
  letter-spacing: 0.08em;
  color: var(--c-text-mute);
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
  color: var(--c-text-mute);
  font-weight: 500;
  font-size: var(--fs-meta);
}

.route {
  display: grid;
  grid-template-columns: 110px minmax(0, 1fr) auto;
  gap: var(--sp-2);
  align-items: center;
  margin-bottom: 6px;
}

.breakers {
  margin: 0;
  padding: 0;
  list-style: none;
}

.breakers li {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: 6px 0;
  border-bottom: 1px solid var(--c-line);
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

.dot.half_open {
  background: var(--c-warn);
}

.alert {
  padding: var(--sp-3);
  border-left: 3px solid var(--c-fault);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
}

.two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}
</style>
