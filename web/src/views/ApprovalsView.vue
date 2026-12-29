<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LCheckbox from '@design/ui/LCheckbox.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { notify } from '@design/lib/toast'
import { useSession } from '@/stores/session'

interface ApprovalRow {
  id: string
  tool_call_id: string
  skill_key: string
  action: string
  status: string
  requested_by: string
  requested_at: string
  reason: string
}

interface SkillRow {
  key: string
  name: string
}

const session = useSession()
const rows = ref<ApprovalRow[]>([])
const skills = ref<SkillRow[]>([])
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const selected = ref<string[]>([])
const deciding = ref(false)
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null

const pending = computed(() => rows.value.filter((row) => row.status === 'pending'))

function waiting(iso: string): string {
  const at = new Date(iso).getTime()
  if (Number.isNaN(at)) return '—'
  const minutes = Math.max(0, Math.round((now.value - at) / 60000))
  if (minutes < 60) return `${minutes} 分钟`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时 ${minutes % 60} 分`
  return `${Math.floor(hours / 24)} 天 ${hours % 24} 小时`
}

function overdue(iso: string): boolean {
  const at = new Date(iso).getTime()
  return !Number.isNaN(at) && now.value - at > 60 * 60 * 1000
}

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [approvalsRes, skillsRes] = await Promise.allSettled([
      client.get<ApprovalRow[]>('/approvals', { params: { status: 'pending' } }),
      client.get<SkillRow[]>('/skills'),
    ])
    if (skillsRes.status === 'fulfilled' && Array.isArray(skillsRes.value.data)) {
      skills.value = skillsRes.value.data
    }
    if (approvalsRes.status !== 'fulfilled') throw approvalsRes.reason
    const data = approvalsRes.value.data
    rows.value = data
    selected.value = selected.value.filter((id) => data.some((row) => row.id === id))
  } catch (err) {
    const flags = flagsFrom(err, '审批列表读取失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

/** 能力的中文名优先；拿不到名字时退回 key，不编造。 */
function skillName(key: string): string {
  const hit = skills.value.find((item) => item.key === key)
  return hit && hit.name ? hit.name : key || '高风险调用'
}

/** 用户标识只露头尾：完整 id 对排障有用，但不该占满一行。 */
function shortId(id: string): string {
  const text = String(id || '')
  if (!text) return '—'
  return text.length <= 14 ? text : `${text.slice(0, 8)}…${text.slice(-4)}`
}

/** 提交时间按本地时区的月-日 时:分显示；等待时长另有列。 */
function stamp(iso: string): string {
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return '—'
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(at.getMonth() + 1)}-${pad(at.getDate())} ${pad(at.getHours())}:${pad(at.getMinutes())}`
}

function toggle(id: string) {
  selected.value = selected.value.includes(id)
    ? selected.value.filter((item) => item !== id)
    : [...selected.value, id]
}

function allSelected(): boolean {
  return pending.value.length > 0 && pending.value.every((row) => selected.value.includes(row.id))
}

function toggleAll() {
  selected.value = allSelected() ? [] : pending.value.map((row) => row.id)
}

async function decideOne(id: string, status: 'approved' | 'rejected') {
  await client.post(`/approvals/${id}/decision`, { status, reason: '' })
}

async function decide(ids: string[], status: 'approved' | 'rejected') {
  if (!ids.length) return
  deciding.value = true
  let ok = 0
  const failed: string[] = []
  for (const id of ids) {
    try {
      await decideOne(id, status)
      ok += 1
    } catch {
      failed.push(id)
    }
  }
  deciding.value = false
  if (ok) notify.ok(`${status === 'approved' ? '已批准' : '已拒绝'} ${ok} 项`)
  if (failed.length) notify.error(`${failed.length} 项处理失败，可能已被他人处理`)
  await load()
}

onMounted(() => {
  void load()
  timer = setInterval(() => {
    now.value = Date.now()
  }, 30000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="CONFIRM"
        title="等你确认"
        description="高风险动作在这里等你点头。等待时长按提交时间计算，越久越靠前。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton
            size="sm"
            variant="solid"
            :disabled="!session.isAdmin || !selected.length"
            :loading="deciding"
            @click="decide(selected, 'approved')"
          >
            批准所选 {{ selected.length || '' }}
          </LButton>
          <LButton
            size="sm"
            variant="danger"
            :disabled="!session.isAdmin || !selected.length"
            :loading="deciding"
            @click="decide(selected, 'rejected')"
          >
            拒绝所选
          </LButton>
        </template>
        <template #meta>
          <span class="state-cell"><LLamp :state="pending.length ? 'warn' : 'ok'" />{{ pending.length }} 项待处理</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="待确认列表"
        @retry="load"
        @refresh="load"
      />
      <p v-if="!session.isAdmin" class="hint">只有管理员可以批准或拒绝；你可以查看到待办内容与等待时长。</p>
      <LSkeleton v-if="loading" :rows="4" />

      <template v-else>
        <LEmpty
          v-if="pending.length === 0"
          title="没有待处理的审批"
          hint="高风险工具调用触发后会出现在这里。可以先去能力页查看已注册工具。"
        />
        <div v-if="pending.length === 0" class="empty-action">
          <LButton size="sm" variant="plain" @click="$router.push('/skills')">前往能力</LButton>
        </div>

        <section v-else class="inbox surface">
          <header class="inbox__head">
            <LCheckbox :model-value="allSelected()" label="全选" @update:model-value="toggleAll" />
            <span class="inbox__count">{{ pending.length }} 项等你确认</span>
          </header>
          <ul class="rows">
            <li v-for="row in pending" :key="row.id" class="row" :class="{ 'is-overdue': overdue(row.requested_at) }">
              <LCheckbox :model-value="selected.includes(row.id)" @update:model-value="toggle(row.id)" />
              <div class="row__main">
                <p class="row__title">
                  <span class="row__name">{{ skillName(row.skill_key) }}</span>
                  <span class="row__action">{{ row.action || '调用工具' }}</span>
                </p>
                <p class="row__meta">
                  发起人 <span class="is-mono" :title="row.requested_by">{{ shortId(row.requested_by) }}</span>
                  · 提交 {{ stamp(row.requested_at) }}
                </p>
              </div>
              <div class="row__wait">
                <LEtchLabel text="已等待" />
                <span class="row__duration" :class="{ 'is-overdue': overdue(row.requested_at) }">
                  {{ waiting(row.requested_at) }}
                </span>
              </div>
              <div class="row__acts">
              <LButton size="sm" variant="outline" :disabled="!session.isAdmin || deciding" @click="decide([row.id], 'approved')">
                  批准
                </LButton>
                <LButton size="sm" variant="plain" :disabled="!session.isAdmin || deciding" @click="decide([row.id], 'rejected')">
                  拒绝
                </LButton>
              </div>
            </li>
          </ul>
        </section>
      </template>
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

.hint {
  margin-bottom: var(--sp-4);
  font-size: var(--fs-meta);
  color: var(--c-warn);
}

.empty-action {
  display: flex;
  justify-content: center;
  margin-top: calc(-1 * var(--sp-3));
}

.inbox {
  padding: var(--sp-4) var(--sp-5);
}

.inbox__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  padding-bottom: var(--sp-3);
  border-bottom: 1px solid var(--c-line);
}

.inbox__count {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.rows {
  display: flex;
  flex-direction: column;
}

.row {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) 130px auto;
  align-items: center;
  gap: var(--sp-4);
  padding: var(--sp-4) 0;
  border-bottom: 1px solid var(--c-line);
}

.row:last-child {
  border-bottom: 0;
}

.row.is-overdue {
  border-left: 2px solid var(--c-warn);
  padding-left: var(--sp-3);
}

.row__title {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  font-size: var(--fs-body);
  font-weight: 500;
  color: var(--c-text);
}

.row__action {
  color: var(--c-text-dim);
  font-weight: 400;
  font-size: var(--fs-meta);
}

.row__meta {
  margin-top: var(--sp-1);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.row__wait {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.row__duration {
  font-family: var(--f-mono);
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.row__duration.is-overdue {
  color: var(--c-warn);
}

.row__acts {
  display: flex;
  gap: var(--sp-2);
}

@media (max-width: 1100px) {
  .row {
    grid-template-columns: 28px minmax(0, 1fr);
  }
  .row__wait,
  .row__acts {
    grid-column: 2;
  }
}
</style>
