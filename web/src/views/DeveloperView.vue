<script setup lang="ts">
/** 开发者能力：SDK、工具输入契约、事件订阅、沙箱、应用发布与开发者配额。 */
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LSelect from '@design/ui/LSelect.vue'
import LTable from '@design/ui/LTable.vue'
import LTag from '@design/ui/LTag.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { when } from '@/lib/format'
import { notify } from '@design/lib/toast'

interface SdkRow {
  name: string
  version: string
  url: string
  checksum: string
  notes: string
}

interface SchemaRow {
  skill_key: string
  schema: Record<string, unknown>
}

interface SubRow {
  key: string
  events: string[]
  target_url: string
  enabled: boolean
}

interface SandboxRow {
  id: string
  language: string
  executed: boolean
  status: string
  reason: string
  at: string
  stdout?: string
  stderr?: string
  exit_code?: number | null
  duration_ms?: number
  timed_out?: boolean
  image?: string
  redacted?: number
}

interface SandboxStatus {
  executor: string
  image: string
  distro: string
  available: boolean
  detail: string
  timeout_seconds: number
  memory: string
  cpus: string
  languages: string[]
  isolation: Record<string, string>
}

interface AppRow {
  id: string
  key: string
  name: string
  status: string
}

interface ReleaseRow {
  version: string
  status: string
  notes: string
  at: string
}

interface DevRow {
  user_id: string
  name: string
  rpm: number
  daily_tokens: number
  status: string
}

const section = ref('sdk')
const sections = [
  { label: 'SDK', value: 'sdk' },
  { label: '工具契约', value: 'schema' },
  { label: '事件订阅', value: 'subs' },
  { label: '沙箱', value: 'sandbox' },
  { label: '应用', value: 'apps' },
  { label: '开发者', value: 'accounts' },
]

const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)

const sdkRows = ref<SdkRow[]>([])
const schemaRows = ref<SchemaRow[]>([])
const subs = ref<SubRow[]>([])
const sandboxRuns = ref<SandboxRow[]>([])
const sandboxStatus = ref<SandboxStatus | null>(null)
const apps = ref<AppRow[]>([])
const releases = ref<ReleaseRow[]>([])
const developers = ref<DevRow[]>([])

const activeApp = ref('')
const sdkForm = reactive({ name: '', version: '', checksum: '', url: '', notes: '' })
const schemaForm = reactive({ skill_key: '', schema_text: '{\n  "type": "object",\n  "required": [],\n  "properties": {}\n}' })
const subForm = reactive({ key: '', events: '', target_url: '', secret_env: '' })
const sandboxForm = reactive({ language: 'python', code: 'print("hello ruopu")' })
const sandboxResult = ref<SandboxRow | null>(null)
const appForm = reactive({ key: '', name: '', description: '' })
const releaseForm = reactive({ version: '', notes: '' })
const devForm = reactive({ user_id: '', name: '', rpm: '60', daily_tokens: '200000' })

const sdkColumns = [
  { key: 'name', title: 'SDK', width: '180px' },
  { key: 'version', title: '版本', width: '120px', mono: true },
  { key: 'url', title: '下载地址', grow: true, mono: true },
  { key: 'checksum', title: '校验和', width: '200px', mono: true },
]

const schemaColumns = [
  { key: 'skill_key', title: '工具', width: '220px', mono: true },
  { key: 'schema_text', title: '输入契约（JSON）', grow: true, mono: true },
]

const subColumns = [
  { key: 'key', title: '订阅', width: '180px', mono: true },
  { key: 'events_text', title: '事件', grow: true },
  { key: 'target_url', title: '回调地址', width: '280px', mono: true },
  { key: 'enabled', title: '状态', width: '90px' },
]

const sandboxColumns = [
  { key: 'language', title: '语言', width: '90px', mono: true },
  { key: 'exit', title: '执行结果', width: '140px' },
  { key: 'reason', title: '说明', grow: true },
  { key: 'at', title: '提交时间', width: '170px', mono: true },
]

/** 执行结果的状态口径：超时与失败必须分开显示，混成一个「失败」会掩盖资源问题。 */
const SANDBOX_STATUS_LABEL: Record<string, string> = {
  executed: '已执行',
  failed: '脚本报错',
  timeout: '超时回收',
  not_started: '未执行',
}

const appColumns = [
  { key: 'key', title: '标识', width: '160px', mono: true },
  { key: 'name', title: '名称', grow: true },
  { key: 'status', title: '状态', width: '100px' },
]

const releaseColumns = [
  { key: 'version', title: '版本', width: '110px', mono: true },
  { key: 'status', title: '状态', width: '100px' },
  { key: 'at', title: '发布时间', width: '170px', mono: true },
  { key: 'notes', title: '说明', grow: true },
]

const devColumns = [
  { key: 'user_id', title: '账号', width: '200px', mono: true },
  { key: 'name', title: '名称', grow: true },
  { key: 'rpm', title: '每分钟请求', width: '110px', mono: true },
  { key: 'daily_tokens', title: '每日 token', width: '120px', mono: true },
  { key: 'status', title: '状态', width: '90px' },
]

const schemaTableRows = computed(() =>
  schemaRows.value.map((row) => ({
    skill_key: row.skill_key,
    schema_text: JSON.stringify(row.schema),
  })),
)

const subTableRows = computed(() =>
  subs.value.map((row) => ({ ...row, events_text: row.events.join('、') })),
)

const sandboxTableRows = computed(() =>
  sandboxRuns.value.map((row) => ({
    ...row,
    exit: SANDBOX_STATUS_LABEL[row.status] ?? (row.executed ? '已执行' : '未执行'),
  })),
)

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [sdk, schema, sub, box, boxStatus, app, dev] = await Promise.all([
      client.get<SdkRow[]>('/developer/sdk'),
      client.get<SchemaRow[]>('/skills/schemas'),
      client.get<SubRow[]>('/developer/subscriptions'),
      client.get<SandboxRow[]>('/developer/sandbox'),
      client.get<SandboxStatus>('/developer/sandbox/status'),
      client.get<AppRow[]>('/developer/apps'),
      client.get<DevRow[]>('/developer/accounts'),
    ])
    sdkRows.value = sdk.data
    schemaRows.value = schema.data
    subs.value = sub.data
    sandboxRuns.value = box.data
    sandboxStatus.value = boxStatus.data
    apps.value = app.data
    developers.value = dev.data
    if (!activeApp.value && app.data.length) activeApp.value = app.data[0].id
    if (activeApp.value) await loadReleases(activeApp.value)
  } catch (error) {
    const flags = flagsFrom(error, '开发者数据加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function loadReleases(appId: string) {
  if (!appId) {
    releases.value = []
    return
  }
  try {
    const { data } = await client.get<ReleaseRow[]>(`/developer/apps/${appId}/releases`)
    releases.value = data
  } catch (error) {
    notify.error(apiError(error, '版本列表加载失败'))
  }
}

async function publishSdk() {
  try {
    await client.post('/developer/sdk', { ...sdkForm })
    notify.ok('SDK 版本已登记')
    sdkForm.name = ''
    sdkForm.version = ''
    sdkForm.url = ''
    sdkForm.checksum = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '登记 SDK 失败'))
  }
}

async function saveSchema() {
  let parsed: Record<string, unknown>
  try {
    parsed = JSON.parse(schemaForm.schema_text)
  } catch {
    notify.error('输入契约不是合法 JSON')
    return
  }
  try {
    await client.put(`/skills/${encodeURIComponent(schemaForm.skill_key.trim())}/schema`, { schema: parsed })
    notify.ok('工具输入契约已保存')
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存契约失败'))
  }
}

async function saveSub() {
  try {
    await client.post('/developer/subscriptions', {
      key: subForm.key.trim(),
      events: subForm.events
        .split(/[,，\s]+/)
        .map((item) => item.trim())
        .filter(Boolean),
      target_url: subForm.target_url.trim(),
      secret_env: subForm.secret_env.trim(),
    })
    notify.ok('订阅已创建；回调带 HMAC 签名，失败按退避重试')
    subForm.key = ''
    subForm.events = ''
    subForm.target_url = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '创建订阅失败'))
  }
}

async function runSandbox() {
  try {
    const { data } = await client.post<SandboxRow>('/developer/sandbox', { ...sandboxForm })
    sandboxResult.value = data
    if (data.status === 'executed') notify.ok('沙箱已执行')
    else if (data.status === 'timeout') notify.error('执行超时，容器已强制回收')
    else if (data.status === 'failed') notify.error('脚本报错，见错误输出')
    else notify.info('已登记，但未执行（见说明）')
    await load()
  } catch (error) {
    notify.error(apiError(error, '提交沙箱任务失败'))
  }
}

async function createApp() {
  try {
    await client.post('/developer/apps', { ...appForm })
    notify.ok('应用已创建')
    appForm.key = ''
    appForm.name = ''
    appForm.description = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '创建应用失败'))
  }
}

function selectApp(row: Record<string, unknown>) {
  activeApp.value = String(row.id ?? '')
  void loadReleases(activeApp.value)
}

async function publishRelease() {
  if (!activeApp.value) {
    notify.error('先选择一个应用')
    return
  }
  try {
    await client.post(`/developer/apps/${activeApp.value}/releases`, { ...releaseForm })
    notify.ok('版本已发布')
    releaseForm.version = ''
    releaseForm.notes = ''
    await loadReleases(activeApp.value)
  } catch (error) {
    notify.error(apiError(error, '发布版本失败'))
  }
}

async function saveDeveloper() {
  try {
    await client.post('/developer/accounts', {
      user_id: devForm.user_id.trim(),
      name: devForm.name.trim(),
      rpm: Number(devForm.rpm),
      daily_tokens: Number(devForm.daily_tokens),
    })
    notify.ok('开发者配额已保存')
    devForm.user_id = ''
    devForm.name = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存开发者配额失败'))
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="DEVELOPER"
        title="开发者"
        description="接入 SDK、声明工具输入契约、订阅事件、试跑沙箱、发布应用与设置开发者配额。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" :loading="loading" @click="load">刷新</LButton>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="5"
        context="Developer"
        @retry="load"
        @refresh="load"
      />

      <LSegmented v-model="section" :options="sections" size="sm" label="开发者分区" />

      <template v-if="!loading && !errorText && !unknownError">
        <section v-if="section === 'sdk'" class="pane">
          <h2 class="pane__title">SDK 版本</h2>
          <div class="form">
            <div class="two">
              <LField label="名称">
                <LInput v-model="sdkForm.name" mono placeholder="ruopu-sdk-python" />
              </LField>
              <LField label="版本">
                <LInput v-model="sdkForm.version" mono placeholder="0.3.0" />
              </LField>
            </div>
            <LField label="下载地址">
              <LInput v-model="sdkForm.url" mono placeholder="https://…" />
            </LField>
            <div class="two">
              <LField label="校验和">
                <LInput v-model="sdkForm.checksum" mono placeholder="sha256:…" />
              </LField>
              <LField label="说明">
                <LInput v-model="sdkForm.notes" />
              </LField>
            </div>
            <LButton size="sm" variant="solid" @click="publishSdk">登记版本</LButton>
          </div>
          <LEmpty v-if="!sdkRows.length" title="还没有登记 SDK" hint="登记后调用方可按版本与校验和核对产物。" compact />
          <LTable label="SDK 版本" v-else :columns="sdkColumns" :rows="sdkRows as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else-if="section === 'schema'" class="pane">
          <h2 class="pane__title">工具输入契约</h2>
          <div class="form">
            <LField label="工具标识" hint="与「能力」页注册的工具 key 一致">
              <LInput v-model="schemaForm.skill_key" mono placeholder="knowledge.search" />
            </LField>
            <LField label="JSON Schema" hint="调用前按此校验入参，缺必填或类型不符会被拒绝">
              <LTextarea v-model="schemaForm.schema_text" :rows="8" mono />
            </LField>
            <LButton size="sm" variant="solid" @click="saveSchema">保存契约</LButton>
          </div>
          <LEmpty v-if="!schemaRows.length" title="还没有自定义契约" hint="未声明契约的工具按自由入参调用。" compact />
          <LTable label="工具输入契约" v-else :columns="schemaColumns" :rows="schemaTableRows as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else-if="section === 'subs'" class="pane">
          <h2 class="pane__title">事件订阅</h2>
          <div class="form">
            <div class="two">
              <LField label="订阅标识">
                <LInput v-model="subForm.key" mono placeholder="ticket-sync" />
              </LField>
              <LField label="签名密钥环境变量名">
                <LInput v-model="subForm.secret_env" mono placeholder="WEBHOOK_SECRET" />
              </LField>
            </div>
            <LField label="事件" hint="用逗号分隔，例如 run.completed approval.decided">
              <LInput v-model="subForm.events" mono placeholder="run.completed approval.decided" />
            </LField>
            <LField label="回调地址">
              <LInput v-model="subForm.target_url" mono placeholder="https://example.com/hooks/ruopu" />
            </LField>
            <LButton size="sm" variant="solid" @click="saveSub">创建订阅</LButton>
          </div>
          <LEmpty v-if="!subs.length" title="还没有订阅" hint="订阅后每次事件都会带签名投递，失败按退避重试并进死信。" compact />
          <LTable label="事件订阅" v-else :columns="subColumns" :rows="subTableRows as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else-if="section === 'sandbox'" class="pane">
          <h2 class="pane__title">沙箱试跑</h2>
          <p class="hint">
            脚本在一次性容器中执行：无网络、只读根、非 root、内存与 CPU 限额、超时强制回收。
            引擎不可用时只登记任务并说明原因，绝不在服务进程内直接运行不可信代码。
          </p>
          <div v-if="sandboxStatus" class="result">
            <LLamp :state="sandboxStatus.available ? 'ok' : 'off'" />
            <LTag :tone="sandboxStatus.available ? 'ok' : 'warn'" dense mono>
              {{ sandboxStatus.available ? '引擎可用' : '引擎不可用' }}
            </LTag>
            <span class="mono">
              {{ sandboxStatus.image }} · 超时 {{ sandboxStatus.timeout_seconds }}s ·
              内存 {{ sandboxStatus.memory }} · CPU {{ sandboxStatus.cpus }}
            </span>
            <span v-if="!sandboxStatus.available">{{ sandboxStatus.detail }}</span>
          </div>
          <p v-if="sandboxStatus" class="hint">
            隔离：无网络（{{ sandboxStatus.isolation.network }}）· 根文件系统
            {{ sandboxStatus.isolation.rootfs }} · {{ sandboxStatus.isolation.user }} ·
            capability {{ sandboxStatus.isolation.capabilities }}
          </p>
          <div class="form">
            <LField label="语言">
              <LSelect
                v-model="sandboxForm.language"
                :options="[
                  { label: 'Python', value: 'python' },
                  { label: 'Node.js', value: 'node' },
                ]"
              />
            </LField>
            <LField label="代码">
              <LTextarea v-model="sandboxForm.code" :rows="8" mono />
            </LField>
            <LButton size="sm" variant="solid" @click="runSandbox">提交试跑</LButton>
          </div>
          <div v-if="sandboxResult" class="result">
            <LTag :tone="sandboxResult.status === 'executed' ? 'ok' : 'warn'" dense mono>
              {{ SANDBOX_STATUS_LABEL[sandboxResult.status] ?? '未执行' }}
            </LTag>
            <span v-if="sandboxResult.reason">{{ sandboxResult.reason }}</span>
            <span v-if="sandboxResult.duration_ms !== undefined" class="mono">
              用时 {{ sandboxResult.duration_ms }}ms
              <template v-if="sandboxResult.exit_code !== null && sandboxResult.exit_code !== undefined">
                · 退出码 {{ sandboxResult.exit_code }}
              </template>
              <template v-if="sandboxResult.redacted"> · 脱敏 {{ sandboxResult.redacted }} 处</template>
            </span>
          </div>
          <div v-if="sandboxResult?.stdout" class="result">
            <LEtchLabel text="标准输出" />
            <pre class="sandbox-out">{{ sandboxResult.stdout }}</pre>
          </div>
          <div v-if="sandboxResult?.stderr" class="result">
            <LEtchLabel text="错误输出" />
            <pre class="sandbox-out">{{ sandboxResult.stderr }}</pre>
          </div>
          <LEmpty v-if="!sandboxRuns.length" title="还没有试跑记录" compact />
          <LTable label="沙箱试跑" v-else :columns="sandboxColumns" :rows="sandboxTableRows as unknown as Record<string, unknown>[]" @row-click="() => undefined" />
        </section>

        <section v-else-if="section === 'apps'" class="pane">
          <h2 class="pane__title">应用与版本</h2>
          <div class="form">
            <div class="two">
              <LField label="应用标识">
                <LInput v-model="appForm.key" mono placeholder="contract-review" />
              </LField>
              <LField label="名称">
                <LInput v-model="appForm.name" placeholder="合同审查" />
              </LField>
            </div>
            <LField label="说明">
              <LInput v-model="appForm.description" />
            </LField>
            <LButton size="sm" variant="solid" @click="createApp">创建应用</LButton>
          </div>
          <LEmpty v-if="!apps.length" title="还没有应用" hint="把一组能力与流程打包成可发布的应用。" compact />
          <LTable
            label="应用与版本"
            v-else
            :columns="appColumns"
            :rows="apps as unknown as Record<string, unknown>[]"
            :current-key="activeApp"
            @row-click="selectApp"
          >
            <!-- 行点击只服务鼠标；键盘用户用这个按钮选中应用 -->
            <template #cell-key="{ row }">
              <button
                type="button"
                class="app-open"
                :aria-pressed="activeApp === String(row.id)"
                @click.stop="selectApp(row)"
              >
                {{ row.key }}
              </button>
            </template>
          </LTable>

          <h3 class="pane__sub">发布版本</h3>
          <div class="form">
            <div class="two">
              <LField label="版本">
                <LInput v-model="releaseForm.version" mono placeholder="0.2.0" />
              </LField>
              <LField label="说明">
                <LInput v-model="releaseForm.notes" />
              </LField>
            </div>
            <LButton size="sm" variant="outline" :disabled="!activeApp" @click="publishRelease">发布到选中应用</LButton>
          </div>
          <LEmpty v-if="!releases.length" title="选中应用后显示其版本历史" compact />
          <LTable label="发布版本" v-else :columns="releaseColumns" :rows="releases as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else class="pane">
          <h2 class="pane__title">开发者配额</h2>
          <div class="form">
            <div class="two">
              <LField label="账号 ID">
                <LInput v-model="devForm.user_id" mono placeholder="usr_..." />
              </LField>
              <LField label="名称">
                <LInput v-model="devForm.name" placeholder="集成方" />
              </LField>
            </div>
            <div class="two">
              <LField label="每分钟请求">
                <LInput v-model="devForm.rpm" mono />
              </LField>
              <LField label="每日 token">
                <LInput v-model="devForm.daily_tokens" mono />
              </LField>
            </div>
            <LButton size="sm" variant="solid" @click="saveDeveloper">保存配额</LButton>
          </div>
          <LEmpty v-if="!developers.length" title="还没有开发者配额" hint="未登记的账号按团队默认限额。" compact />
          <LTable label="开发者配额" v-else :columns="devColumns" :rows="developers as unknown as Record<string, unknown>[]" />
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.app-open {
  padding: 0;
  border: 0;
  background: none;
  font-family: var(--f-mono);
  font-size: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.app-open:hover {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.app-open:active {
  color: var(--c-accent-press);
}

.app-open:focus-visible {
  outline: 1px solid var(--c-signal);
  outline-offset: 2px;
}

.app-open[aria-pressed='true'] {
  color: var(--c-accent);
}

.pane {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-4) 0;
  border-top: 1px solid var(--c-line);
}

.pane__title {
  margin: 0;
  font-size: var(--fs-md);
  font-weight: 600;
}

.pane__sub {
  margin: var(--sp-3) 0 0;
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  max-width: 640px;
}

.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-3);
}

.hint {
  margin: 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

/* 沙箱输出：等宽、可换行、限高滚动，避免大段输出把整页撑长 */
.sandbox-out {
  margin: 0;
  padding: var(--sp-3);
  max-height: 240px;
  overflow: auto;
  background: var(--c-surface-2);
  border: 1px solid var(--c-line);
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  line-height: var(--lh-snug);
  white-space: pre-wrap;
  word-break: break-all;
}

.alert {
  margin: 0;
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid var(--c-fault);
  background: var(--c-surface-2);
  font-size: var(--fs-sm);
  color: var(--c-fault);
}

.result {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-3);
  border: 1px solid var(--c-line);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

@media (max-width: 1000px) {
  .two {
    grid-template-columns: 1fr;
  }
}
</style>
