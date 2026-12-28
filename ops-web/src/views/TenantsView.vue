<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDrawer from '@design/ui/LDrawer.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import LStat from '@design/ui/LStat.vue'
import LTable from '@design/ui/LTable.vue'
import { api, apiError } from '@/api/client'
import { notify } from '@design'
import { num, when } from '@/lib/format'
import {
  planLabel,
  statusLabel,
  summarize,
  type TenantDetail,
  type TenantListResponse,
  type TenantRow,
} from '@/lib/tenants'

const keyword = ref('')
const page = ref(1)
const pageSize = 20
const rows = ref<TenantRow[]>([])
const total = ref(0)
const loading = ref(true)
const errorText = ref('')

const detailOpen = ref(false)
const detail = ref<TenantDetail | null>(null)
const detailLoading = ref(false)

const confirmOpen = ref(false)
const pendingTarget = ref<'active' | 'suspended'>('suspended')
const pendingRow = ref<TenantDetail | null>(null)
const submitting = ref(false)

const columns = [
  { key: 'name', title: '租户' },
  { key: 'plan', title: '套餐', width: '100px' },
  { key: 'status', title: '状态', width: '110px' },
  { key: 'members', title: '成员', width: '80px', align: 'right' as const, mono: true },
  { key: 'tokens_30d', title: '30 天 tokens', width: '130px', align: 'right' as const, mono: true },
  { key: 'created_at', title: '创建', width: '176px', mono: true },
]

const counts = computed(() => summarize(rows.value))
const confirmTitle = computed(() => (pendingTarget.value === 'suspended' ? '停用该租户？' : '恢复该租户？'))
const confirmText = computed(() =>
  pendingTarget.value === 'suspended'
    ? '停用后该租户的所有成员会立即被拒绝：现有令牌与 API Key 都会失效，登录也会返回 403。这是一次影响全部成员的操作。'
    : '恢复后该租户成员会立即恢复访问，原有令牌无需重新签发即可继续使用。',
)

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const params = new URLSearchParams({ page: String(page.value), page_size: String(pageSize) })
    if (keyword.value.trim()) params.set('keyword', keyword.value.trim())
    const data = await api<TenantListResponse>(`/ops/tenants?${params.toString()}`)
    rows.value = data.items
    total.value = data.total
  } catch (err) {
    errorText.value = apiError(err, '租户列表读取失败')
  } finally {
    loading.value = false
  }
}

async function openDetail(row: TenantRow) {
  detailOpen.value = true
  detailLoading.value = true
  detail.value = null
  try {
    detail.value = await api<TenantDetail>(`/ops/tenants/${row.id}`)
  } catch (err) {
    notify.error(apiError(err, '租户详情读取失败'))
  } finally {
    detailLoading.value = false
  }
}

function askToggle(target: 'active' | 'suspended') {
  if (!detail.value) return
  pendingRow.value = detail.value
  pendingTarget.value = target
  confirmOpen.value = true
}

async function confirmToggle() {
  if (!pendingRow.value) return
  submitting.value = true
  try {
    const updated = await api<TenantDetail>(`/ops/tenants/${pendingRow.value.id}/status`, {
      method: 'POST',
      body: JSON.stringify({ status: pendingTarget.value, reason: '运营台操作' }),
    })
    detail.value = updated
    notify.ok(pendingTarget.value === 'suspended' ? '租户已停用' : '租户已恢复')
    confirmOpen.value = false
    await load()
  } catch (err) {
    notify.error(apiError(err, '操作失败'))
  } finally {
    submitting.value = false
  }
}

function onSearch() {
  page.value = 1
  void load()
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <header class="head">
        <div>
          <LEtchLabel text="TENANTS · 跨租户" />
          <h1 class="head__title">租户总览</h1>
          <p class="head__lede">查看每个租户的套餐、状态与近 30 天用量；只可停用或恢复，不能修改套餐、配额、隔离形态或品牌。</p>
        </div>
        <div class="head__actions">
          <LInput v-model="keyword" placeholder="搜索名称或 slug" class="head__search" @keyup.enter="onSearch" />
          <LButton variant="outline" @click="onSearch">搜索</LButton>
          <LButton variant="ghost" @click="load">刷新</LButton>
        </div>
      </header>

      <section class="summary">
        <LStat label="当前页租户" :value="counts.total" unit="个" :hint="`共 ${total} 个`" />
        <LStat label="运行中" :value="counts.active" unit="个" tone="neutral" />
        <LStat label="已停用" :value="counts.suspended" unit="个" :tone="counts.suspended ? 'warn' : 'neutral'" />
      </section>

      <p v-if="errorText" class="alert">{{ errorText }}</p>
      <LSkeleton v-if="loading" :rows="5" />

      <template v-else>
        <LEmpty
          v-if="rows.length === 0"
          title="没有匹配的租户"
          hint="换个关键字再试，或清空搜索查看全部租户。"
        />
        <section v-else class="table surface">
          <LTable label="租户总览"
            :columns="columns"
            :rows="rows as unknown as Record<string, unknown>[]"
            @row-click="(row) => openDetail(row as unknown as TenantRow)"
          >
            <template #cell-name="{ row }">
              <span class="name">{{ (row as unknown as TenantRow).name }}</span>
              <span class="slug is-mono">{{ (row as unknown as TenantRow).slug }}</span>
            </template>
            <template #cell-plan="{ row }">{{ planLabel((row as unknown as TenantRow).plan) }}</template>
            <template #cell-status="{ row }">
              <span class="state-cell">
                <LLamp :state="statusLabel((row as unknown as TenantRow).status).tone" />
                {{ statusLabel((row as unknown as TenantRow).status).text }}
              </span>
            </template>
            <template #cell-members="{ row }">{{ (row as unknown as TenantRow).members }}</template>
            <template #cell-tokens_30d="{ row }">{{ num((row as unknown as TenantRow).tokens_30d) }}</template>
            <template #cell-created_at="{ row }">{{ when((row as unknown as TenantRow).created_at) }}</template>
          </LTable>
        </section>
      </template>
    </div>

    <LDrawer v-model="detailOpen" title="租户详情" :description="detail?.name || '读取中…'" :width="520">
      <LSkeleton v-if="detailLoading" :rows="6" />
      <template v-else-if="detail">
        <section class="facts">
          <div><span>slug</span><b class="is-mono">{{ detail.slug }}</b></div>
          <div><span>状态</span><b class="state-cell"><LLamp :state="statusLabel(detail.status).tone" />{{ statusLabel(detail.status).text }}</b></div>
          <div><span>套餐</span><b>{{ planLabel(detail.plan) }}</b></div>
          <div><span>隔离形态</span><b>{{ detail.is_dedicated ? '独享库' : '共享库' }}</b></div>
          <div><span>成员 / 席位</span><b>{{ detail.members }} / {{ detail.seat_limit }}</b></div>
          <div><span>文档</span><b>{{ detail.documents }}</b></div>
          <div><span>会话</span><b>{{ detail.sessions }}</b></div>
          <div><span>待审批</span><b>{{ detail.pending_approvals }}</b></div>
          <div><span>30 天 tokens</span><b class="is-mono">{{ num(detail.tokens_30d) }}</b></div>
          <div><span>最近会话</span><b>{{ detail.last_session_at ? when(detail.last_session_at) : '—' }}</b></div>
          <div><span>创建</span><b>{{ when(detail.created_at) }}</b></div>
        </section>

        <p class="readonly">套餐、配额、隔离形态与品牌均为只读展示；运营台不提供修改入口。</p>

        <div class="danger-zone">
          <LEtchLabel text="状态操作" />
          <p class="danger-zone__hint">
            停用会立即拦截该租户的全部访问；恢复后原令牌可继续使用。
          </p>
          <LButton
            v-if="detail.status === 'active'"
            variant="danger"
            :disabled="detail.is_ops_tenant"
            @click="askToggle('suspended')"
          >
            停用该租户
          </LButton>
          <LButton v-else variant="solid" @click="askToggle('active')">恢复该租户</LButton>
        </div>
      </template>
    </LDrawer>

    <LDialog v-model="confirmOpen" :title="confirmTitle" :description="confirmText">
      <p class="confirm-name">{{ pendingRow?.name }} · <span class="is-mono">{{ pendingRow?.slug }}</span></p>
      <template #footer>
        <LButton variant="ghost" @click="confirmOpen = false">取消</LButton>
        <LButton
          :variant="pendingTarget === 'suspended' ? 'danger' : 'solid'"
          :loading="submitting"
          @click="confirmToggle"
        >
          {{ pendingTarget === 'suspended' ? '确认停用' : '确认恢复' }}
        </LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
.head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-6);
  flex-wrap: wrap;
  margin-bottom: var(--sp-5);
}

.head__title {
  margin-top: var(--sp-2);
  font-family: var(--f-display);
  font-size: var(--fs-display);
  letter-spacing: var(--ls-display);
  color: var(--c-text);
}

.head__lede {
  margin-top: var(--sp-2);
  max-width: 62ch;
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.head__actions {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.head__search {
  width: 220px;
}

.summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-4);
  margin-bottom: var(--sp-5);
}

.summary :deep(.lstat) {
  padding: var(--sp-4) var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
}

.alert {
  margin-bottom: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  font-size: var(--fs-meta);
}

.table {
  padding: var(--sp-2) var(--sp-4) var(--sp-4);
}

.name {
  color: var(--c-text);
}

.slug {
  margin-left: var(--sp-3);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.facts {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.facts > div {
  display: grid;
  grid-template-columns: 120px minmax(0, 1fr);
  gap: var(--sp-3);
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--c-line);
  font-size: var(--fs-sm);
}

.facts span {
  color: var(--c-text-mute);
}

.facts b {
  font-weight: 500;
  color: var(--c-text);
}

.readonly {
  margin-top: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border-left: 2px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.danger-zone {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  margin-top: var(--sp-5);
  padding-top: var(--sp-4);
  border-top: 1px solid var(--c-line);
}

.danger-zone__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.confirm-name {
  font-size: var(--fs-sm);
  color: var(--c-text);
}

@media (max-width: 1100px) {
  .summary {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 760px) {
  .head__actions {
    width: 100%;
  }

  .head__search {
    flex: 1 1 auto;
    width: auto;
    min-width: 0;
  }

  /* 表格已折叠成卡片，外层不再套第二层卡片边框 */
  .table {
    padding: 0;
    border: 0;
    background: transparent;
    box-shadow: none;
  }
}
</style>
