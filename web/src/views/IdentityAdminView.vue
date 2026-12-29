<script setup lang="ts">
/** 团队设置 · 组织与身份：部门、用户属性、角色权限、身份源与多因素、配置中心、导出与系统信息。 */
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LSelect from '@design/ui/LSelect.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LTable from '@design/ui/LTable.vue'
import LTag from '@design/ui/LTag.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface Department {
  id: string
  name: string
  parent_id: string
}

interface UserAttr {
  user_id: string
  department: string
  job_level: string
  data_level: string
  title: string
}

interface Role {
  key: string
  name: string
  permissions: string[]
}

interface Idp {
  provider: string
  issuer: string
  mode: string
  mfa_required: boolean
  enabled: boolean
  secret_present: boolean
}

interface ConfigRow {
  key: string
  value: string
  scope: string
  secret: boolean
}

interface ExportRow {
  id: string
  data_type: string
  format: string
  status: string
  note: string
  at: string
}

interface SystemInfo {
  app: string
  sales_mode: string
  database: string
  llm_configured: boolean
  versions: { component: string; version: string; note: string; at: string }[]
}

const section = ref('org')
const sections = [
  { label: '组织', value: 'org' },
  { label: '权限', value: 'roles' },
  { label: '身份', value: 'idp' },
  { label: '配置', value: 'config' },
  { label: '导出', value: 'export' },
  { label: '系统', value: 'system' },
]

const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)

const departments = ref<Department[]>([])
const attributes = ref<UserAttr[]>([])
const roles = ref<Role[]>([])
const idps = ref<Idp[]>([])
const configs = ref<ConfigRow[]>([])
const exports = ref<ExportRow[]>([])
const system = ref<SystemInfo | null>(null)

// 「无上级」需要一个真实值：reka-ui 的 SelectItem 明确拒绝空字符串
// （空值在受控 Select 里被当成「清除选择」，会抛运行时错误），
// 因此用哨兵值表示，提交时再映射回空。
const NO_PARENT = '__none__'
const deptForm = reactive({ name: '', parent_id: NO_PARENT })
const attrForm = reactive({ user_id: '', department: '', job_level: '', data_level: 'internal', title: '' })
const roleForm = reactive({ key: '', name: '', permissions: '' })
const idpForm = reactive({
  provider: '',
  issuer: '',
  client_id: '',
  secret_env: '',
  mode: 'local_oidc',
  mfa_required: false,
})
const mfaForm = reactive({ user_id: '', secret_env: '', confirmed: false })
const challengeForm = reactive({ challenge: '', code: '' })
const configForm = reactive({ key: '', value: '', scope: 'feature', secret: false })
const exportForm = reactive({ data_type: 'audit', format: 'csv' })
const versionForm = reactive({ component: '', version: '', note: '' })

const deptEditor = useForm()
const attrEditor = useForm()
const roleEditor = useForm()
const idpEditor = useForm()
const configEditor = useForm()
const versionEditor = useForm()

const levelOptions = [
  { label: 'public 公开', value: 'public' },
  { label: 'internal 内部', value: 'internal' },
  { label: 'confidential 机密', value: 'confidential' },
  { label: 'secret 绝密', value: 'secret' },
]

const exportTypes = [
  { label: '对话 chat', value: 'chat' },
  { label: '文档 documents', value: 'documents' },
  { label: '审计 audit', value: 'audit' },
  { label: '用量 usage', value: 'usage' },
]

const deptColumns = [
  { key: 'name', title: '部门', grow: true },
  { key: 'parent_id', title: '上级', width: '200px', mono: true },
]

const attrColumns = [
  { key: 'user_id', title: '账号', width: '200px', mono: true },
  { key: 'department', title: '部门', width: '140px' },
  { key: 'job_level', title: '职级', width: '100px' },
  { key: 'data_level', title: '密级', width: '120px', mono: true },
  { key: 'title', title: '职务', grow: true },
]

const roleColumns = [
  { key: 'key', title: '标识', width: '140px', mono: true },
  { key: 'name', title: '名称', width: '160px' },
  { key: 'permissions', title: '权限', grow: true },
]

const idpColumns = [
  { key: 'provider', title: '身份源', width: '160px', mono: true },
  { key: 'issuer', title: '签发方', grow: true },
  { key: 'mode', title: '模式', width: '120px', mono: true },
  { key: 'mfa_required', title: '强制多因素', width: '110px' },
  { key: 'enabled', title: '状态', width: '90px' },
]

const configColumns = [
  { key: 'key', title: '配置项', width: '220px', mono: true },
  { key: 'value', title: '取值', grow: true, mono: true },
  { key: 'scope', title: '范围', width: '110px' },
  { key: 'secret', title: '类型', width: '90px' },
]

const exportColumns = [
  { key: 'data_type', title: '数据类型', width: '120px' },
  { key: 'format', title: '格式', width: '80px', mono: true },
  { key: 'status', title: '状态', width: '100px' },
  { key: 'at', title: '提交时间', width: '170px', mono: true },
  { key: 'note', title: '说明', grow: true },
]

const versionColumns = [
  { key: 'component', title: '组件', width: '180px', mono: true },
  { key: 'version', title: '版本', width: '120px', mono: true },
  { key: 'at', title: '登记时间', width: '170px', mono: true },
  { key: 'note', title: '说明', grow: true },
]

const deptOptions = computed(() => [
  { label: '（无上级）', value: NO_PARENT },
  ...departments.value.map((row) => ({ label: row.name, value: row.id })),
])

const summary = computed(() => {
  const info = system.value
  if (!info) return []
  return [
    { label: '应用', value: `${info.app}` },
    { label: '售卖形态', value: info.sales_mode },
    { label: '数据库', value: info.database },
    { label: '真实模型', value: info.llm_configured ? '已配置' : '未配置（桩通道）' },
  ]
})

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [dept, attr, role, idp, cfg, exp, sys] = await Promise.all([
      client.get<Department[]>('/admin/departments'),
      client.get<UserAttr[]>('/admin/departments/attributes'),
      client.get<Role[]>('/admin/roles'),
      client.get<Idp[]>('/admin/idps'),
      client.get<ConfigRow[]>('/admin/config'),
      client.get<ExportRow[]>('/admin/data-export'),
      client.get<SystemInfo>('/admin/system'),
    ])
    departments.value = dept.data
    attributes.value = attr.data
    roles.value = role.data
    idps.value = idp.data
    configs.value = cfg.data
    exports.value = exp.data
    system.value = sys.data
  } catch (error) {
    const flags = flagsFrom(error, '组织与身份数据加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function addDepartment() {
  if (!deptEditor.check(deptForm, { name: [{ kind: 'required', label: '部门名称' }, { kind: 'length', max: 80 }] })) {
    return
  }
  try {
    await client.post('/admin/departments', {
      ...deptForm,
      parent_id: deptForm.parent_id === NO_PARENT ? '' : deptForm.parent_id,
    })
    notify.ok('部门已创建')
    deptForm.name = ''
    deptForm.parent_id = NO_PARENT
    await load()
  } catch (error) {
    notify.error(apiError(error, '创建部门失败'))
  }
}

async function saveAttributes() {
  if (!attrEditor.check(attrForm, { user_id: [{ kind: 'required', label: '账号 ID' }] })) {
    return
  }
  try {
    await client.put(`/admin/departments/users/${encodeURIComponent(attrForm.user_id.trim())}/attributes`, {
      department: attrForm.department,
      job_level: attrForm.job_level,
      data_level: attrForm.data_level,
      title: attrForm.title,
    })
    notify.ok('用户属性已保存，后续权限判定按新属性生效')
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存用户属性失败'))
  }
}

async function saveRole() {
  // 角色标识会被后端用作权限判定的键，格式与 skill key 同口径：仅字母数字与 ._-
  if (
    !roleEditor.check(roleForm, {
      key: [
        { kind: 'required', label: '角色标识' },
        { kind: 'length', max: 60 },
        { kind: 'pattern', re: /^[A-Za-z0-9._-]+$/, message: t('form.roleKeyFormat') },
      ],
      name: [{ kind: 'required', label: '角色名称' }, { kind: 'length', max: 80 }],
    })
  ) {
    return
  }
  try {
    await client.post('/admin/roles', {
      key: roleForm.key.trim(),
      name: roleForm.name.trim(),
      permissions: roleForm.permissions
        .split(/[,，\s]+/)
        .map((item) => item.trim())
        .filter(Boolean),
    })
    notify.ok('角色已保存')
    roleForm.key = ''
    roleForm.name = ''
    roleForm.permissions = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存角色失败'))
  }
}

async function saveIdp() {
  // oidc 模式下后端要求 issuer 可发现；local_oidc 是本机自签断言，不需要
  const idpRules =
    idpForm.mode === 'oidc'
      ? {
          provider: [{ kind: 'required' as const, label: '标识' }],
          issuer: [
            { kind: 'required' as const, label: '签发方' },
            { kind: 'url' as const, message: t('form.issuerUrl') },
          ],
          client_id: [{ kind: 'required' as const, label: '客户端 ID' }],
        }
      : { provider: [{ kind: 'required' as const, label: '标识' }] }
  if (!idpEditor.check(idpForm, idpRules)) {
    return
  }
  try {
    await client.post('/admin/idps', { ...idpForm })
    notify.ok('身份源已保存；密钥只存环境变量名，是否就绪见「密钥就绪」列')
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存身份源失败'))
  }
}

async function saveMfa() {
  try {
    const { data } = await client.post('/admin/mfa-factors', { ...mfaForm })
    notify.ok(`多因素凭据已登记${data.confirmed ? '并确认' : '（待确认）'}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '登记多因素凭据失败'))
  }
}

async function verifyMfa() {
  try {
    await client.post('/auth/mfa', { challenge: challengeForm.challenge.trim(), code: challengeForm.code.trim() })
    notify.ok('多因素验证通过')
    challengeForm.challenge = ''
    challengeForm.code = ''
  } catch (error) {
    notify.error(apiError(error, '多因素验证失败'))
  }
}

async function saveConfig() {
  if (
    !configEditor.check(configForm, {
      key: [
        { kind: 'required', label: '配置项' },
        { kind: 'pattern', re: /^[a-z0-9_.]+$/i, message: t('form.configKeyFormat') },
      ],
      value: [{ kind: 'required', label: '取值' }],
    })
  ) {
    return
  }
  try {
    await client.put('/admin/config', { ...configForm })
    notify.ok('配置已保存；密钥类配置只回显掩码')
    configForm.key = ''
    configForm.value = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '保存配置失败'))
  }
}

async function submitExport() {
  try {
    const { data } = await client.post('/admin/data-export', { ...exportForm })
    notify.ok(`导出任务已提交（${data.id}），状态 ${data.status}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '提交导出失败'))
  }
}

async function addVersion() {
  if (
    !versionEditor.check(versionForm, {
      component: [{ kind: 'required', label: '组件' }],
      version: [{ kind: 'required', label: '版本' }],
    })
  ) {
    return
  }
  try {
    await client.post('/admin/system/versions', { ...versionForm })
    notify.ok('版本记录已登记')
    versionForm.component = ''
    versionForm.version = ''
    versionForm.note = ''
    await load()
  } catch (error) {
    notify.error(apiError(error, '登记版本失败'))
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="IDENTITY"
        title="组织与身份"
        description="部门与密级、角色权限、身份源与多因素、配置中心、数据导出与系统信息。"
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
        context="IdentityAdmin"
        @retry="load"
        @refresh="load"
      />

      <LSegmented v-model="section" :options="sections" size="sm" label="身份分区" />

      <template v-if="!loading && !errorText && !unknownError">
        <section v-if="section === 'org'" class="grid2">
          <div class="pane">
            <h2 class="pane__title">部门</h2>
            <div class="form">
              <LField label="部门名称" name="name" :error="deptEditor.errors.name" required>
                <LInput v-model="deptForm.name" placeholder="例如 法务部" />
              </LField>
              <LField label="上级部门">
                <LSelect v-model="deptForm.parent_id" :options="deptOptions" />
              </LField>
              <LButton size="sm" variant="solid" @click="addDepartment">新建部门</LButton>
            </div>
            <LEmpty v-if="!departments.length" title="还没有部门" hint="建立部门后即可把成员按部门与密级授权。" compact />
            <LTable label="部门" v-else :columns="deptColumns" :rows="departments as unknown as Record<string, unknown>[]" />
          </div>

          <div class="pane">
            <h2 class="pane__title">用户属性</h2>
            <div class="form">
              <LField label="账号 ID" name="user_id" :error="attrEditor.errors.user_id">
                <LInput v-model="attrForm.user_id" mono placeholder="usr_..." />
              </LField>
              <div class="two">
                <LField label="部门">
                  <LInput v-model="attrForm.department" placeholder="法务部" />
                </LField>
                <LField label="职级">
                  <LInput v-model="attrForm.job_level" placeholder="P6" />
                </LField>
              </div>
              <div class="two">
                <LField label="数据密级">
                  <LSelect v-model="attrForm.data_level" :options="levelOptions" />
                </LField>
                <LField label="职务">
                  <LInput v-model="attrForm.title" placeholder="合同审核" />
                </LField>
              </div>
              <LButton size="sm" variant="solid" @click="saveAttributes">保存属性</LButton>
            </div>
            <LEmpty v-if="!attributes.length" title="还没有属性记录" hint="为成员设置部门与密级后，属性权限才生效。" compact />
            <LTable label="用户属性" v-else :columns="attrColumns" :rows="attributes as unknown as Record<string, unknown>[]" />
          </div>
        </section>

        <section v-else-if="section === 'roles'" class="pane">
          <h2 class="pane__title">角色与权限</h2>
          <div class="form">
            <div class="two">
              <LField label="角色标识" name="key" :error="roleEditor.errors.key" required>
                <LInput v-model="roleForm.key" mono placeholder="contract_reviewer" />
              </LField>
              <LField label="角色名称" name="name" :error="roleEditor.errors.name" required>
                <LInput v-model="roleForm.name" placeholder="合同审核员" />
              </LField>
            </div>
            <LField label="权限清单" hint="用逗号或空格分隔，例如 document.read document.approve">
              <LInput v-model="roleForm.permissions" mono placeholder="document.read document.approve" />
            </LField>
            <LButton size="sm" variant="solid" @click="saveRole">保存角色</LButton>
          </div>
          <LEmpty v-if="!roles.length" title="还没有自定义角色" hint="内置 member / admin / owner 仍然有效。" compact />
          <LTable label="角色与权限" v-else :columns="roleColumns" :rows="roles as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else-if="section === 'idp'" class="grid2">
          <div class="pane">
            <h2 class="pane__title">身份源（SSO）</h2>
            <div class="form">
              <div class="two">
                <LField label="标识" name="provider" :error="idpEditor.errors.provider" required>
                  <LInput v-model="idpForm.provider" mono placeholder="corp-oidc" />
                </LField>
                <LField label="签发方" name="issuer" :error="idpEditor.errors.issuer">
                  <LInput v-model="idpForm.issuer" mono placeholder="https://idp.example.com" />
                </LField>
              </div>
              <div class="two">
                <LField label="客户端 ID" name="client_id" :error="idpEditor.errors.client_id">
                  <LInput v-model="idpForm.client_id" mono />
                </LField>
                <LField label="密钥环境变量名" hint="只保存变量名，不接收明文密钥">
                  <LInput v-model="idpForm.secret_env" mono placeholder="CORP_OIDC_SECRET" />
                </LField>
              </div>
              <LField
                label="模式"
                hint="oidc：按 IdP 的 discovery + JWKS 验签（生产）；local_oidc：HMAC 断言，仅用于离线验证"
              >
                <LSelect
                  v-model="idpForm.mode"
                  :options="[
                    { label: 'OIDC 单点登录', value: 'oidc' },
                    { label: 'local_oidc（离线契约）', value: 'local_oidc' },
                  ]"
                />
              </LField>
              <LSwitch v-model="idpForm.mfa_required" label="该身份源强制多因素" />
              <LButton size="sm" variant="solid" @click="saveIdp">保存身份源</LButton>
            </div>
            <LEmpty
              v-if="!idps.length"
              title="还没有身份源"
              hint="填写 IdP 的 issuer 与 client_id 并选 oidc 即为真实单点登录；local_oidc 只用于没有 IdP 时的离线验证。"
              compact
            />
            <LTable label="身份源（SSO）" v-else :columns="idpColumns" :rows="idps as unknown as Record<string, unknown>[]" />
          </div>

          <div class="pane">
            <h2 class="pane__title">多因素（TOTP）</h2>
            <div class="form">
              <LField label="账号 ID">
                <LInput v-model="mfaForm.user_id" mono placeholder="usr_..." />
              </LField>
              <LField label="密钥环境变量名">
                <LInput v-model="mfaForm.secret_env" mono placeholder="MFA_SECRET_OPS" />
              </LField>
              <LSwitch v-model="mfaForm.confirmed" label="标记为已确认" />
              <LButton size="sm" variant="solid" @click="saveMfa">登记凭据</LButton>
            </div>
            <h3 class="pane__sub">验证</h3>
            <div class="form">
              <LField label="挑战">
                <LInput v-model="challengeForm.challenge" mono placeholder="SSO 返回的 challenge" />
              </LField>
              <LField label="6 位验证码">
                <LInput v-model="challengeForm.code" mono placeholder="123456" />
              </LField>
              <LButton size="sm" variant="outline" @click="verifyMfa">验证</LButton>
            </div>
            <p class="hint">
              挑战由身份源校验通过后签发，有效期 5 分钟；验证码按 30 秒窗口校验，允许前后一个窗口。
            </p>
          </div>
        </section>

        <section v-else-if="section === 'config'" class="pane">
          <h2 class="pane__title">配置中心</h2>
          <div class="form">
            <div class="two">
              <LField label="配置项" name="key" :error="configEditor.errors.key" required>
                <LInput v-model="configForm.key" mono placeholder="retrieval.hybrid_weight" />
              </LField>
              <LField label="范围">
                <LSelect
                  v-model="configForm.scope"
                  :options="[
                    { label: 'feature 功能开关', value: 'feature' },
                    { label: 'limit 限额', value: 'limit' },
                    { label: 'integration 集成', value: 'integration' },
                  ]"
                />
              </LField>
            </div>
            <LField label="取值" name="value" :error="configEditor.errors.value" required>
              <LInput v-model="configForm.value" mono />
            </LField>
            <LSwitch v-model="configForm.secret" label="密钥类（只回显掩码）" />
            <LButton size="sm" variant="solid" @click="saveConfig">保存配置</LButton>
          </div>
          <LEmpty v-if="!configs.length" title="还没有配置项" hint="未设置的项一律按代码内默认值运行。" compact />
          <LTable label="配置中心" v-else :columns="configColumns" :rows="configs as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else-if="section === 'export'" class="pane">
          <h2 class="pane__title">数据导出与删除</h2>
          <div class="form">
            <div class="two">
              <LField label="数据类型">
                <LSelect v-model="exportForm.data_type" :options="exportTypes" />
              </LField>
              <LField label="格式">
                <LSelect
                  v-model="exportForm.format"
                  :options="[
                    { label: 'CSV', value: 'csv' },
                    { label: 'JSON', value: 'json' },
                  ]"
                />
              </LField>
            </div>
            <LButton size="sm" variant="solid" @click="submitExport">提交导出</LButton>
            <p class="hint">
              导出任务会登记到队列并留痕；成员删除在「团队设置 · 成员」里完成，删除动作写审计。
            </p>
          </div>
          <LEmpty v-if="!exports.length" title="还没有导出任务" compact />
          <LTable label="数据导出与删除" v-else :columns="exportColumns" :rows="exports as unknown as Record<string, unknown>[]" />
        </section>

        <section v-else class="pane">
          <h2 class="pane__title">系统信息与版本</h2>
          <div v-if="system" class="facts">
            <div v-for="item in summary" :key="item.label" class="fact">
              <span class="fact__label">{{ item.label }}</span>
              <span class="fact__value">{{ item.value }}</span>
            </div>
          </div>
          <div class="form">
            <div class="two">
              <LField label="组件" name="component" :error="versionEditor.errors.component" required>
                <LInput v-model="versionForm.component" mono placeholder="agent-runtime" />
              </LField>
              <LField label="版本" name="version" :error="versionEditor.errors.version" required>
                <LInput v-model="versionForm.version" mono placeholder="0.2.2-rc.5" />
              </LField>
            </div>
            <LField label="说明">
              <LInput v-model="versionForm.note" />
            </LField>
            <LButton size="sm" variant="solid" @click="addVersion">登记版本</LButton>
          </div>
          <LEmpty v-if="!system?.versions.length" title="还没有版本记录" hint="登记后可在此核对各组件实际运行版本。" compact />
          <LTable label="系统信息与版本"
            v-else
            :columns="versionColumns"
            :rows="(system?.versions ?? []) as unknown as Record<string, unknown>[]"
          />
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.grid2 {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: var(--sp-6);
  align-items: start;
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
  font-weight: 500;
}

.pane__sub {
  margin: var(--sp-2) 0 0;
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  max-width: 560px;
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
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 1px;
  background: var(--c-line);
  border: 1px solid var(--c-line);
}

.fact {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--sp-3);
  background: var(--c-surface);
}

.fact__label {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  letter-spacing: 0.06em;
}

.fact__value {
  font-family: var(--f-mono);
  font-size: var(--fs-sm);
}

@media (max-width: 1000px) {
  .grid2,
  .two {
    grid-template-columns: 1fr;
  }
}
</style>
