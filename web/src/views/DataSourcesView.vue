<script setup lang="ts">
/** 数据源接入：注册、连接测试、启停归档、手动同步、健康与字段级血缘。 */
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDrawer from '@design/ui/LDrawer.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import LTable from '@design/ui/LTable.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import type { FormSchema } from '@/lib/validate'
import { when } from '@/lib/format'
import { notify } from '@design/lib/toast'

interface SourceRow {
  id: string
  name: string
  kind: string
  owner: string
  data_level: string
  connect_mode: string
  sync_mode: string
  status: string
  last_cursor: string
  last_synced_at: string | null
  health?: { status: string; last_error: string; failure_streak: number } | null
  connector?: { last_test_ok: boolean | null; last_test_at: string | null; last_test_detail: string } | null
}

interface LineageRow {
  id: string
  source_id: string
  document_id: string
  field_name: string
  target_field: string
}

const KIND_LABEL: Record<string, string> = {
  file: '文件目录',
  object: '对象存储',
  db: '关系库',
  oa: '业务系统',
  api: '接口推送',
  web: '网页采集',
}

const LEVEL_LABEL: Record<string, string> = {
  public: '公开',
  internal: '内部',
  confidential: '机密',
  secret: '绝密',
}

const STATUS_LABEL: Record<string, string> = {
  active: '已启用',
  disabled: '已停用',
  archived: '已归档',
}

const rows = ref<SourceRow[]>([])
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const keyword = ref('')
const busyId = ref('')

const createOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const sourceForm = useForm()
const form = reactive({
  name: '',
  kind: 'file',
  owner: '',
  data_level: 'internal',
  connect_mode: 'pull',
  sync_mode: 'manual',
  auth_basis: '',
  root: '',
  pattern: '',
  bucket: '',
  endpoint: '',
  dsn: '',
  target: '',
  incremental_key: '',
  base_url: '',
  transport: 'rest',
  domains: '',
})

const detailOpen = ref(false)
const detail = ref<SourceRow | null>(null)
const lineage = ref<LineageRow[]>([])
const lineageLoading = ref(false)

const kindOptions = Object.entries(KIND_LABEL).map(([value, label]) => ({ value, label }))
const levelOptions = Object.entries(LEVEL_LABEL).map(([value, label]) => ({ value, label }))
const modeOptions = [
  { value: 'manual', label: '手动' },
  { value: 'scheduled', label: '定时' },
]

const stats = computed(() => ({
  total: rows.value.length,
  active: rows.value.filter((item) => item.status === 'active').length,
  unhealthy: rows.value.filter((item) => item.health && item.health.status === 'failing').length,
  synced: rows.value.filter((item) => item.last_synced_at).length,
}))

const columns = [
  { key: 'name', title: '名称与类型', grow: true },
  { key: 'data_level', title: '数据等级', width: '96px' },
  { key: 'sync_mode', title: '同步方式', width: '96px' },
  { key: 'status', title: '状态', width: '110px' },
  { key: 'last_synced_at', title: '最近同步', width: '140px' },
  { key: 'actions', title: '', width: '196px' },
]

function configPayload(): Record<string, unknown> {
  if (form.kind === 'file') {
    return { root: form.root.trim(), pattern: form.pattern.trim() || '*' }
  }
  if (form.kind === 'object') {
    return { bucket: form.bucket.trim(), endpoint: form.endpoint.trim() }
  }
  if (form.kind === 'db') {
    return {
      dsn: form.dsn.trim(),
      target: form.target.trim(),
      incremental_key: form.incremental_key.trim(),
    }
  }
  if (form.kind === 'web') {
    return {
      domains: form.domains
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
    }
  }
  return { base_url: form.base_url.trim(), transport: form.transport.trim() || 'rest' }
}

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<{ items: SourceRow[] }>('/data-sources', {
      params: keyword.value ? { keyword: keyword.value } : {},
    })
    rows.value = data.items
  } catch (error) {
    const flags = flagsFrom(error, '读取数据源失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

function resetForm() {
  Object.assign(form, {
    name: '',
    kind: 'file',
    owner: '',
    data_level: 'internal',
    connect_mode: 'pull',
    sync_mode: 'manual',
    auth_basis: '',
    root: '',
    pattern: '',
    bucket: '',
    endpoint: '',
    dsn: '',
    target: '',
    incremental_key: '',
    base_url: '',
    transport: 'rest',
    domains: '',
  })
  formError.value = ''
}

async function createSource() {
  // 规则与后端同口径：名称与授权依据必填；连接配置按类型分别要求
  // （见 backend/app/services/datasource.py 的 215–375 行）
  const schema: FormSchema<typeof form> = {
    name: [{ kind: 'required', label: '数据源名称' }, { kind: 'length', max: 160 }],
    auth_basis: [{ kind: 'required', label: '授权依据' }],
    root: [{ kind: 'required', label: '目录' }],
    bucket: [{ kind: 'required', label: '桶名' }],
    dsn: [{ kind: 'required', label: '连接串' }],
    target: [{ kind: 'required', label: '表或视图' }],
    base_url: [{ kind: 'url' }],
  }
  const scoped: FormSchema<typeof form> = { name: schema.name, auth_basis: schema.auth_basis }
  if (form.kind === 'file') {
    scoped.root = schema.root
  } else if (form.kind === 'object') {
    scoped.bucket = schema.bucket
  } else if (form.kind === 'db') {
    scoped.dsn = schema.dsn
    scoped.target = schema.target
  } else if (form.kind === 'oa') {
    scoped.base_url = schema.base_url
  }
  if (!sourceForm.check(form, scoped)) {
    formError.value = ''
    return
  }
  saving.value = true
  formError.value = ''
  try {
    await client.post('/data-sources', {
      name: form.name.trim(),
      kind: form.kind,
      owner: form.owner.trim(),
      data_level: form.data_level,
      connect_mode: form.connect_mode,
      sync_mode: form.sync_mode,
      auth_basis: form.auth_basis.trim(),
      config: configPayload(),
    })
    createOpen.value = false
    notify.ok('数据源已创建')
    resetForm()
    await load()
  } catch (error) {
    // 字段级错误挂到控件上，其余（名称重复等）留在顶部横条
    if (!sourceForm.accept(error)) formError.value = apiError(error, '创建失败')
  } finally {
    saving.value = false
  }
}

async function setStatus(row: SourceRow, status: string) {
  busyId.value = row.id
  try {
    await client.post(`/data-sources/${row.id}/status`, { status })
    notify.ok(`已${STATUS_LABEL[status] ?? status}：${row.name}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '状态变更失败'))
  } finally {
    busyId.value = ''
  }
}

async function testConn(row: SourceRow) {
  busyId.value = row.id
  try {
    const { data } = await client.post<{ ok: boolean; detail: string }>(
      `/data-sources/${row.id}/test`,
    )
    if (data.ok) notify.ok(`连接正常：${data.detail}`)
    else notify.error(`连接失败：${data.detail}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '连接测试失败'))
  } finally {
    busyId.value = ''
  }
}

async function sync(row: SourceRow) {
  busyId.value = row.id
  try {
    const { data } = await client.post<{ status: string; imported: number; skipped: number }>(
      `/data-sources/${row.id}/sync`,
      { mode: row.sync_mode === 'scheduled' ? 'incremental' : 'full' },
    )
    notify.ok(`同步完成：导入 ${data.imported} 份，跳过 ${data.skipped} 份`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '同步失败'))
  } finally {
    busyId.value = ''
  }
}

async function openDetail(row: SourceRow) {
  detail.value = row
  detailOpen.value = true
  lineage.value = []
  lineageLoading.value = true
  try {
    const { data } = await client.get<{ items: LineageRow[] }>(`/data-sources/${row.id}/lineage`)
    lineage.value = data.items
  } catch (error) {
    notify.error(apiError(error, '读取血缘失败'))
  } finally {
    lineageLoading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="SOURCES"
        title="数据源"
        description="把文件、数据库、业务系统与网页接进来，按计划同步成可用资料；每条资料都能追到来源。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" :loading="loading" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" @click="createOpen = true">新建数据源</LButton>
        </template>
      </PageHeader>

      <section class="stats" aria-label="数据源概况">
        <div><span>数据源</span><b>{{ stats.total }}</b></div>
        <div><span>已启用</span><b>{{ stats.active }}</b></div>
        <div><span>同步异常</span><b class="warn">{{ stats.unhealthy }}</b></div>
        <div><span>已同步过</span><b>{{ stats.synced }}</b></div>
      </section>

      <div class="bar">
        <LInput v-model="keyword" placeholder="按名称或负责人筛选" @keyup.enter="load" />
        <LButton size="sm" variant="outline" @click="load">筛选</LButton>
      </div>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="4"
        context="DataSources"
        @retry="load"
        @refresh="load"
      />

      <LEmpty
        v-else-if="rows.length === 0"
        title="还没有数据源"
        hint="先建一个本地目录数据源，把手上的资料同步进来。"
      >
        <LButton size="sm" variant="solid" @click="createOpen = true">新建数据源</LButton>
      </LEmpty>

      <LTable label="数据源" v-else :columns="columns" :rows="rows as unknown as Record<string, unknown>[]">
        <template #cell-name="{ row }">
          <div class="name">
            <span>{{ (row as unknown as SourceRow).name }}</span>
            <span class="sub">
              {{ KIND_LABEL[(row as unknown as SourceRow).kind] ?? (row as unknown as SourceRow).kind }}
              <template v-if="(row as unknown as SourceRow).owner">
                · {{ (row as unknown as SourceRow).owner }}
              </template>
            </span>
          </div>
        </template>

        <template #cell-data_level="{ row }">
          {{ LEVEL_LABEL[(row as unknown as SourceRow).data_level] ?? (row as unknown as SourceRow).data_level }}
        </template>

        <template #cell-sync_mode="{ row }">
          {{ (row as unknown as SourceRow).sync_mode === 'scheduled' ? '定时' : '手动' }}
        </template>

        <template #cell-status="{ row }">
          <span class="state-cell">
            <i :class="['dot', `is-${(row as unknown as SourceRow).status}`]" aria-hidden="true" />
            {{ STATUS_LABEL[(row as unknown as SourceRow).status] ?? (row as unknown as SourceRow).status }}
          </span>
        </template>

        <template #cell-last_synced_at="{ row }">
          <span class="mono">{{ when((row as unknown as SourceRow).last_synced_at) }}</span>
        </template>

        <template #cell-actions="{ row }">
          <div class="acts">
            <LButton
              size="sm"
              variant="plain"
              :loading="busyId === (row as unknown as SourceRow).id"
              @click="testConn(row as unknown as SourceRow)"
            >测试</LButton>
            <LButton
              size="sm"
              variant="plain"
              :disabled="(row as unknown as SourceRow).status !== 'active' || busyId === (row as unknown as SourceRow).id"
              @click="sync(row as unknown as SourceRow)"
            >同步</LButton>
            <LButton size="sm" variant="plain" @click="openDetail(row as unknown as SourceRow)">详情</LButton>
            <LButton
              v-if="(row as unknown as SourceRow).status === 'active'"
              size="sm"
              variant="plain"
              @click="setStatus(row as unknown as SourceRow, 'disabled')"
            >停用</LButton>
            <LButton
              v-else-if="(row as unknown as SourceRow).status === 'disabled'"
              size="sm"
              variant="plain"
              @click="setStatus(row as unknown as SourceRow, 'active')"
            >启用</LButton>
            <LButton
              v-if="(row as unknown as SourceRow).status !== 'archived'"
              size="sm"
              variant="plain"
              @click="setStatus(row as unknown as SourceRow, 'archived')"
            >归档</LButton>
          </div>
        </template>
      </LTable>

      <p class="note">
        关系库、对象存储与业务系统在没有对应依赖时会明确回报“连接不可用”，不会把未连通的源显示成正常。
      </p>
    </div>

    <LDialog v-model="createOpen" title="新建数据源" :width="560">
      <p v-if="formError" class="alert" role="alert">{{ formError }}</p>
      <LField label="名称" name="name" :error="sourceForm.errors.name" required>
        <LInput v-model="form.name" placeholder="例如：合同归档目录" />
      </LField>
      <div class="two">
        <LField label="类型">
          <LSelect v-model="form.kind" :options="kindOptions" />
        </LField>
        <LField label="数据等级">
          <LSelect v-model="form.data_level" :options="levelOptions" />
        </LField>
      </div>
      <div class="two">
        <LField label="负责人">
          <LInput v-model="form.owner" placeholder="谁对这个源负责" />
        </LField>
        <LField label="同步方式">
          <LSelect v-model="form.sync_mode" :options="modeOptions" />
        </LField>
      </div>

      <template v-if="form.kind === 'file'">
        <LField label="目录" name="root" :error="sourceForm.errors.root" hint="本机或挂载路径，同步时读取其中的支持格式">
          <LInput v-model="form.root" placeholder="D:\\资料\\合同" />
        </LField>
        <LField label="文件名匹配" hint="默认 *">
          <LInput v-model="form.pattern" placeholder="*.md" />
        </LField>
      </template>

      <template v-else-if="form.kind === 'object'">
        <LField label="桶名" name="bucket" :error="sourceForm.errors.bucket">
          <LInput v-model="form.bucket" placeholder="acme-knowledge" />
        </LField>
        <LField label="端点">
          <LInput v-model="form.endpoint" placeholder="https://s3.example.com" />
        </LField>
      </template>

      <template v-else-if="form.kind === 'db'">
        <LField label="连接串" name="dsn" :error="sourceForm.errors.dsn" hint="SQLAlchemy DSN；库凭据只存在服务端">
          <LInput v-model="form.dsn" placeholder="postgresql+psycopg://user@host/db" />
        </LField>
        <div class="two">
          <LField label="表或视图" name="target" :error="sourceForm.errors.target">
            <LInput v-model="form.target" placeholder="contracts" />
          </LField>
          <LField label="增量字段" hint="定时同步时用它取增量">
            <LInput v-model="form.incremental_key" placeholder="updated_at" />
          </LField>
        </div>
      </template>

      <template v-else-if="form.kind === 'web'">
        <LField label="允许的域名" hint="逗号分隔；不在白名单的链接不采集">
          <LInput v-model="form.domains" placeholder="example.com, docs.example.com" />
        </LField>
      </template>

      <template v-else>
        <LField label="接口地址" name="base_url" :error="sourceForm.errors.base_url">
          <LInput v-model="form.base_url" placeholder="https://erp.example.com/api" />
        </LField>
        <LField label="传输方式">
          <LInput v-model="form.transport" placeholder="rest / webhook" />
        </LField>
      </template>

      <LField label="授权依据" name="auth_basis" :error="sourceForm.errors.auth_basis" required hint="写清依据哪份授权接入，审计会记录">
        <LInput v-model="form.auth_basis" placeholder="例如：2026-11 数据接入协议" />
      </LField>

      <template #footer>
        <LButton size="sm" variant="plain" @click="createOpen = false">取消</LButton>
        <LButton size="sm" variant="solid" :loading="saving" @click="createSource">创建</LButton>
      </template>
    </LDialog>

    <LDrawer v-model="detailOpen" title="数据源详情" :width="520">
      <template v-if="detail">
        <dl class="detail">
          <dt>名称</dt><dd>{{ detail.name }}</dd>
          <dt>类型</dt><dd>{{ KIND_LABEL[detail.kind] ?? detail.kind }}</dd>
          <dt>负责人</dt><dd>{{ detail.owner || '—' }}</dd>
          <dt>数据等级</dt><dd>{{ LEVEL_LABEL[detail.data_level] ?? detail.data_level }}</dd>
          <dt>状态</dt><dd>{{ STATUS_LABEL[detail.status] ?? detail.status }}</dd>
          <dt>最近同步</dt><dd>{{ when(detail.last_synced_at) }}</dd>
          <dt>健康</dt>
          <dd>
            <template v-if="detail.health">
              {{ detail.health.status === 'failing' ? '失败' : '正常' }}
              <template v-if="detail.health.last_error">
                · {{ detail.health.last_error }}
              </template>
              <template v-if="detail.health.failure_streak > 0">
                （连续失败 {{ detail.health.failure_streak }} 次）
              </template>
            </template>
            <template v-else>尚未同步</template>
          </dd>
          <dt>连接测试</dt>
          <dd>
            <template v-if="detail.connector">
              {{ detail.connector.last_test_ok ? '通过' : detail.connector.last_test_ok === false ? '失败' : '未测试' }}
              · {{ when(detail.connector.last_test_at) }}
              <template v-if="detail.connector.last_test_detail">
                <br />{{ detail.connector.last_test_detail }}
              </template>
            </template>
            <template v-else>未配置连接器</template>
          </dd>
        </dl>

        <h3 class="sub-title">字段级血缘</h3>
        <LSkeleton v-if="lineageLoading" :rows="3" />
        <LEmpty v-else-if="lineage.length === 0" compact title="还没有血缘记录" hint="同步过一次后会出现来源字段与目标字段的对应关系。" />
        <ul v-else class="lineage">
          <li v-for="item in lineage" :key="item.id">
            <span class="mono">{{ item.field_name }}</span>
            <span class="arrow">→</span>
            <span class="mono">{{ item.target_field }}</span>
            <span class="sub">文档 {{ item.document_id.slice(-6) }}</span>
          </li>
        </ul>
      </template>
    </LDrawer>
  </div>
</template>

<style scoped>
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
  font-weight: 600;
  color: var(--c-text);
}

.stats b.warn {
  color: var(--c-attention);
}

.bar {
  display: grid;
  grid-template-columns: minmax(0, 280px) auto;
  gap: var(--sp-3);
  align-items: center;
}

.name {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sub {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.acts {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-text-mute);
}

.dot.is-active {
  background: var(--c-ok);
}

.dot.is-disabled {
  background: var(--c-warn);
}

.dot.is-archived {
  background: var(--c-line-strong);
}

.two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}

.alert {
  padding: var(--sp-3) var(--sp-4);
  border-left: 3px solid var(--c-fault);
  background: var(--c-surface-2);
  color: var(--c-text);
}

.note {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.detail {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: 8px var(--sp-3);
  margin: 0 0 var(--sp-5);
}

.detail dt {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.detail dd {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--c-text);
  word-break: break-all;
}

.sub-title {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-sm);
  font-weight: 600;
}

.lineage {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.lineage li {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-sm);
}

.arrow {
  color: var(--c-text-mute);
}

@media (max-width: 900px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
