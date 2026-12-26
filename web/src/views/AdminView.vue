<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LTable from '@design/ui/LTable.vue'
import LTabs from '@design/ui/LTabs.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { num, when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'
import { useSession } from '@/stores/session'

interface Member {
  id: string
  email: string
  display_name: string
  role: string
  status: string
  created_at: string
}

interface Tenant {
  id: string
  name: string
  slug: string
  plan: string
  status: string
  seat_limit: number
  monthly_token_limit: number
  rpm_limit: number
  is_dedicated: boolean
  runtime_endpoint?: { source: string; is_dedicated: boolean; dedicated_configured: boolean; note: string }
  branding: Record<string, string>
}

const session = useSession()

const tab = ref('members')
const members = ref<Member[]>([])
const tenant = ref<Tenant | null>(null)
const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)
const addOpen = ref(false)
const savingTenant = ref(false)

const addForm = reactive({ email: '', role: 'member', display_name: '', password: '' })
const memberForm = useForm()
const tenantForm = reactive({
  name: '',
  monthly_token_limit: '0',
  rpm_limit: '0',
  seat_limit: '20',
  plan: 'standard',
  is_dedicated: false,
  brand_name: '',
  brand_support: '',
})
const teamForm = useForm()

const roleOptions = [
  { label: '成员 member', value: 'member' },
  { label: '管理员 admin', value: 'admin' },
  { label: '所有者 owner', value: 'owner' },
]

const statusOptions = [
  { label: '启用 active', value: 'active' },
  { label: '停用 disabled', value: 'disabled' },
]

const planOptions = [
  { label: '标准 standard', value: 'standard' },
  { label: '企业 enterprise', value: 'enterprise' },
]

const columns = [
  { key: 'display_name', title: '成员' },
  { key: 'email', title: '邮箱', mono: true },
  { key: 'role', title: '角色', width: '96px' },
  { key: 'status', title: '状态', width: '96px' },
  { key: 'created_at', title: '加入于', width: '140px', mono: true },
  { key: 'actions', title: '', width: '196px', align: 'right' as const },
]

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [memberRes, tenantRes] = await Promise.all([
      client.get<Member[]>('/admin/members'),
      client.get<Tenant>('/admin/tenant'),
    ])
    members.value = memberRes.data
    tenant.value = tenantRes.data
    tenantForm.name = tenantRes.data.name
    tenantForm.monthly_token_limit = String(tenantRes.data.monthly_token_limit)
    tenantForm.rpm_limit = String(tenantRes.data.rpm_limit)
    tenantForm.seat_limit = String(tenantRes.data.seat_limit)
    tenantForm.plan = tenantRes.data.plan || 'standard'
    tenantForm.is_dedicated = Boolean(tenantRes.data.is_dedicated)
    tenantForm.brand_name = tenantRes.data.branding?.display_name || ''
    tenantForm.brand_support = tenantRes.data.branding?.support_email || ''
  } catch (err) {
    const flags = flagsFrom(err, '租户数据加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function addMember() {
  if (
    !memberForm.check(addForm, {
      email: [
        { kind: 'required', label: '邮箱' },
        { kind: 'email' },
      ],
      password: [{ kind: 'length', min: 8, max: 128, message: t('form.passwordMin') }],
    })
  ) {
    return
  }
  try {
    const { data } = await client.post<{ initial_password?: string }>('/admin/members', {
      email: addForm.email.trim(),
      role: addForm.role,
      display_name: addForm.display_name.trim(),
      password: addForm.password,
    })
    notify.ok(data.initial_password ? `已添加，初始密码：${data.initial_password}` : '已添加')
    addOpen.value = false
    memberForm.clear()
    addForm.email = ''
    addForm.display_name = ''
    addForm.password = ''
    await load()
  } catch (err) {
    // 409（邮箱已存在）等无法落到字段的错误仍走提示；字段级错误挂到输入框上
    if (!memberForm.accept(err)) notify.error(apiError(err, '添加失败'))
  }
}

async function patchMember(row: Member, patch: { role?: string; status?: string }) {
  try {
    await client.patch(`/admin/members/${row.id}`, patch)
    notify.ok('已更新')
    await load()
  } catch (err) {
    notify.error(apiError(err, '更新失败'))
  }
}

async function saveTenant() {
  if (
    !teamForm.check(tenantForm, {
      monthly_token_limit: [{ kind: 'number', min: 0, integer: true, message: t('form.monthQuota') }],
      rpm_limit: [{ kind: 'number', min: 0, max: 100000, integer: true }],
      seat_limit: [{ kind: 'number', min: 1, max: 1000, integer: true, message: t('form.seatRange') }],
      brand_support: [{ kind: 'email' }],
    })
  ) {
    return
  }
  savingTenant.value = true
  try {
    await client.patch('/admin/tenant', {
      name: tenantForm.name.trim() || undefined,
      monthly_token_limit: Number(tenantForm.monthly_token_limit) || 0,
      rpm_limit: Number(tenantForm.rpm_limit) || 0,
      seat_limit: Number(tenantForm.seat_limit) || 20,
      plan: tenantForm.plan,
      is_dedicated: tenantForm.is_dedicated,
      branding: {
        display_name: tenantForm.brand_name.trim(),
        support_email: tenantForm.brand_support.trim(),
      },
    })
    notify.ok('团队设置已保存')
    teamForm.clear()
    await load()
  } catch (err) {
    if (!teamForm.accept(err)) notify.error(apiError(err, '保存失败'))
  } finally {
    savingTenant.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="TEAM"
        title="团队设置"
        description="成员、角色与团队额度。角色决定能做什么：成员读写，管理员确认与工作流，所有者可改团队设置。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" :disabled="!session.isAdmin" @click="addOpen = true">添加成员</LButton>
        </template>
        <template #meta>
          <span v-if="tenant" class="meta">租户 {{ tenant.name }}</span>
          <span v-if="tenant" class="meta">slug {{ tenant.slug }}</span>
          <span v-if="tenant" class="meta">席位 {{ members.length }} / {{ tenant.seat_limit }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="Admin"
        @retry="load"
        @refresh="load"
      />
      <p v-if="!session.isAdmin" class="hint-note">当前角色只能查看，不能修改成员与团队设置。</p>

      <LTabs
        v-model="tab"
        :items="[
          { key: 'members', label: '成员', hint: String(members.length) },
          { key: 'tenant', label: '团队设置' },
        ]"
      >
        <template #members>
          <LTable label="团队设置"
            :columns="columns"
            :rows="members as unknown as Record<string, unknown>[]"
            :loading="loading"
            empty="还没有成员。"
          >
            <template #cell-display_name="{ row }">
              {{ (row as unknown as Member).display_name || '—' }}
            </template>
            <template #cell-role="{ row }">
              <span class="state-cell">
                <LLamp :state="(row as unknown as Member).role === 'owner' ? 'live' : 'off'" />
                {{ (row as unknown as Member).role }}
              </span>
            </template>
            <template #cell-status="{ row }">
              <span class="state-cell">
                <LLamp :state="(row as unknown as Member).status === 'active' ? 'ok' : 'fault'" />
                {{ (row as unknown as Member).status }}
              </span>
            </template>
            <template #cell-created_at="{ row }">
              {{ when((row as unknown as Member).created_at) }}
            </template>
            <template #cell-actions="{ row }">
              <LButton
                size="sm"
                variant="plain"
                :disabled="!session.isAdmin"
                @click="
                  patchMember(row as unknown as Member, {
                    status: (row as unknown as Member).status === 'active' ? 'disabled' : 'active',
                  })
                "
              >
                切换状态
              </LButton>
              <LButton
                size="sm"
                variant="plain"
                :disabled="!session.isAdmin || (row as unknown as Member).role === 'owner'"
                @click="patchMember(row as unknown as Member, { role: (row as unknown as Member).role === 'admin' ? 'member' : 'admin' })"
              >
                {{ (row as unknown as Member).role === 'admin' ? '降为成员' : '设为管理员' }}
              </LButton>
            </template>
          </LTable>
        </template>

        <template #tenant>
          <div class="tenant">
            <LField label="租户名称" name="name">
              <LInput v-model="tenantForm.name" :disabled="!session.isAdmin" />
            </LField>
            <div class="two">
              <LField
                label="月 token 额度"
                name="monthly_token_limit"
                :error="teamForm.errors.monthly_token_limit"
                hint="0 表示不限制"
              >
                <LInput v-model="tenantForm.monthly_token_limit" mono :disabled="!session.isAdmin" />
              </LField>
              <LField
                label="每分钟请求上限"
                name="rpm_limit"
                :error="teamForm.errors.rpm_limit"
                hint="0 表示不限制"
              >
                <LInput v-model="tenantForm.rpm_limit" mono :disabled="!session.isAdmin" />
              </LField>
            </div>
            <LField label="席位数" name="seat_limit" :error="teamForm.errors.seat_limit">
              <LInput v-model="tenantForm.seat_limit" mono :disabled="!session.isAdmin" />
            </LField>
            <div class="two">
              <LField label="套餐" hint="仅用于报价与展示，不影响功能开关">
                <LSelect v-model="tenantForm.plan" :options="planOptions" :disabled="!session.isAdmin" />
              </LField>
              <LField label="独享库" hint="标记该租户使用独立数据库">
                <LSwitch
                  v-model="tenantForm.is_dedicated"
                  :disabled="!session.isAdmin"
                  label="独享数据库部署"
                />
              </LField>
            </div>
            <p
              v-if="tenant?.runtime_endpoint"
              class="notice"
              :class="{ 'notice--warn': tenant.runtime_endpoint.source === 'fallback' }"
            >
              运行时地址：
              {{
                tenant.runtime_endpoint.source === 'dedicated'
                  ? '专属实例'
                  : tenant.runtime_endpoint.source === 'fallback'
                    ? '实际在共享池'
                    : '共享池'
              }}
              <template v-if="tenant.runtime_endpoint.note"> · {{ tenant.runtime_endpoint.note }}</template>
            </p>
            <div class="two">
              <LField label="品牌显示名" hint="写入元数据，供交付文档与合同引用">
                <LInput v-model="tenantForm.brand_name" :disabled="!session.isAdmin" placeholder="例如 Acme Agent" />
              </LField>
              <LField label="支持邮箱" name="brand_support" :error="teamForm.errors.brand_support">
                <LInput
                  v-model="tenantForm.brand_support"
                  :disabled="!session.isAdmin"
                  placeholder="help@company.com"
                />
              </LField>
            </div>
            <p class="notice">
              品牌字段仅作元数据存储，不会改变控制台主题或替换界面品牌；主题由每位用户在右上角自行切换。
            </p>
            <div v-if="tenant" class="tenant__facts">
              <div><span class="meta">套餐</span><span>{{ tenant.plan }}</span></div>
              <div><span class="meta">状态</span><span>{{ tenant.status }}</span></div>
              <div><span class="meta">隔离形态</span><span>{{ tenant.is_dedicated ? '独享库' : '共享库' }}</span></div>
              <div><span class="meta">当前月额度</span><span class="is-mono">{{ num(tenant.monthly_token_limit) }}</span></div>
            </div>
            <LButton variant="outline" :disabled="!session.isAdmin" :loading="savingTenant" @click="saveTenant">
              保存团队设置
            </LButton>
          </div>
        </template>
      </LTabs>
    </div>

    <LDialog v-model="addOpen" title="添加成员" description="留空密码时由服务端生成初始密码，仅在创建时返回一次。">
      <div class="stack">
        <LField label="邮箱" name="email" :error="memberForm.errors.email" required>
          <LInput v-model="addForm.email" type="email" placeholder="teammate@company.com" />
        </LField>
        <LField label="显示名" name="display_name">
          <LInput v-model="addForm.display_name" placeholder="李四" />
        </LField>
        <LField label="角色" name="role">
          <LSelect v-model="addForm.role" :options="roleOptions" />
        </LField>
        <LField label="初始密码" name="password" :error="memberForm.errors.password" hint="留空自动生成">
          <LInput v-model="addForm.password" type="password" placeholder="••••••••" />
        </LField>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="addOpen = false">取消</LButton>
        <LButton variant="solid" @click="addMember">添加</LButton>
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

.hint-note {
  margin-bottom: var(--sp-4);
  font-size: var(--fs-meta);
  color: var(--c-warn);
}

.tenant {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  max-width: 520px;
}

.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

.tenant__facts {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.tenant__facts > div {
  display: grid;
  grid-template-columns: 120px 1fr;
  gap: var(--sp-4);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

/* ---------- 深色科技主题适配 ---------- */
.tenant {
  max-width: 640px;
  padding: var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.notice {
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-left: 2px solid var(--c-warn);
  border-radius: var(--r-1);
  background: var(--c-warn-wash);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.tenant__facts {
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}
</style>
