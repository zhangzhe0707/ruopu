<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { t } from '@/lib/t'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LDatePicker from '@design/ui/LDatePicker.vue'
import LField from '@design/ui/LField.vue'
import LSearchInput from '@design/ui/LSearchInput.vue'
import LTable from '@design/ui/LTable.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import { client, apiError, downloadText } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { when } from '@/lib/format'
import { notify } from '@design/lib/toast'

interface AuditRow {
  id: string
  actor: string
  action: string
  target: string
  status: string
  detail: string
  created_at: string
}

const rows = ref<AuditRow[]>([])
const loading = ref(false)
const exporting = ref(false)
const errorText = ref('')
const unknownError = ref(false)

const keyword = ref('')
// 搜索框去抖 300ms；点「筛选 / 导出」时必须先把输入同步过来，否则会按旧值查。
const searchInput = ref<{ flush: () => string } | null>(null)
const since = ref('')
const until = ref('')

const columns = [
  { key: 'created_at', title: '时间', width: '150px', mono: true },
  { key: 'actor', title: '操作者', width: '150px' },
  { key: 'action', title: '动作', width: '170px', mono: true },
  { key: 'target', title: '对象', width: '170px' },
  { key: 'status', title: '结果', width: '84px' },
  { key: 'detail', title: '详情' },
]

function params(): Record<string, string> {
  const query: Record<string, string> = {}
  if (keyword.value.trim()) query.q = keyword.value.trim()
  if (since.value) query.since = `${since.value}T00:00:00`
  if (until.value) query.until = `${until.value}T23:59:59`
  return query
}

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<AuditRow[]>('/audit', { params: params() })
    rows.value = data
  } catch (err) {
    const flags = flagsFrom(err, '操作记录日志加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

/** 按钮入口：先 flush 搜索框，再按最新关键词查询。 */
function applyFilters() {
  searchInput.value?.flush()
  void load()
}

async function exportCsv() {
  searchInput.value?.flush()  // 导出用的是同一组 params()，同样不能被去抖拖后
  exporting.value = true
  try {
    const query = new URLSearchParams(params()).toString()
    await downloadText(`/audit/export.csv${query ? `?${query}` : ''}`, 'ruopu-audit.csv')
    notify.ok('已导出 CSV')
  } catch (err) {
    notify.error(apiError(err, '导出失败'))
  } finally {
    exporting.value = false
  }
}

function reset() {
  keyword.value = ''
  since.value = ''
  until.value = ''
  void load()
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="RECORDS"
        title="操作记录"
        description="登录、成员变更、资料入库、工具调用、确认与额度调整都会留痕；可导出 CSV。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="reset">重置</LButton>
          <LButton size="sm" variant="solid" :loading="exporting" @click="exportCsv">导出 CSV</LButton>
        </template>
        <template #meta>
          <span class="meta">记录 {{ rows.length }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="操作记录"
        @retry="load"
        @refresh="load"
      />

      <div class="filters">
        <LField label="关键词" hint="匹配动作、对象或操作者">
          <!-- 去抖 300ms 后取值；回车立即查询，不在构件里做过滤 -->
          <LSearchInput
            ref="searchInput"
            v-model="keyword"
            :label="t('admin.auditKeyword')"
            placeholder="例如 quota 或 member"
            @submit="load"
          />
        </LField>
        <LField label="起始日期">
          <LDatePicker v-model="since" placeholder="不限" />
        </LField>
        <LField label="结束日期">
          <LDatePicker v-model="until" placeholder="不限" />
        </LField>
        <LButton variant="outline" @click="applyFilters">筛选</LButton>
      </div>

      <LTable label="操作记录"
        :columns="columns"
        :rows="rows as unknown as Record<string, unknown>[]"
        :loading="loading"
        empty="当前筛选条件下没有记录。"
      >
        <template #cell-created_at="{ row }">
          {{ when((row as unknown as AuditRow).created_at) }}
        </template>
        <template #cell-status="{ row }">
          <span class="state-cell">
            <LLamp :state="(row as unknown as AuditRow).status === 'failed' ? 'fault' : 'ok'" />
            {{ (row as unknown as AuditRow).status }}
          </span>
        </template>
        <template #cell-detail="{ row }">
          <span class="detail">{{ (row as unknown as AuditRow).detail || '—' }}</span>
        </template>
      </LTable>
    </div>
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

.filters {
  display: grid;
  grid-template-columns: 1.4fr 1fr 1fr auto;
  gap: var(--sp-3);
  align-items: end;
  margin-bottom: var(--sp-4);
}

.detail {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  word-break: break-word;
}

@media (max-width: 860px) {
  .filters {
    grid-template-columns: 1fr;
  }
}

/* ---------- 深色科技主题适配 ---------- */
.filters {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}
</style>
