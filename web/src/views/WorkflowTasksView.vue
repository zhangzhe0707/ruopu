<script setup lang="ts">
/** 流程待办：人工任务的决定、加签、升级与催办。 */
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { when } from '@/lib/format'
import { notify } from '@design/lib/toast'

interface Signoff {
  signer: string
  decision: string
  comment: string
  at: string
}

interface TaskRow {
  id: string
  workflow_id: string
  run_id: string
  node_key: string
  title: string
  assignees: string[]
  mode: string
  status: string
  due_at: string | null
  payload: { input?: string }
  decision_reason: string
  escalated_to: string
  signoffs: Signoff[]
  created_at: string
}

const MODE_LABEL: Record<string, string> = {
  any: '或签',
  all: '会签',
  sequential: '顺序会签',
}

const STATUS_LABEL: Record<string, string> = {
  pending: '待处理',
  escalated: '已升级',
  approved: '已通过',
  rejected: '已拒绝',
}

const rows = ref<TaskRow[]>([])
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const filter = ref('pending')
const busyId = ref('')

const decideOpen = ref(false)
const decideTarget = ref<TaskRow | null>(null)
const decideReason = ref('')
const signerInput = ref('')

const filters = [
  { value: 'pending', label: '待处理' },
  { value: 'escalated', label: '已升级' },
  { value: 'all', label: '全部' },
]

const visible = computed(() => {
  if (filter.value === 'all') return rows.value
  return rows.value.filter((row) => row.status === filter.value)
})

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const params = filter.value === 'all' ? {} : { status: filter.value }
    const { data } = await client.get<TaskRow[]>('/workflows/tasks', { params })
    rows.value = data
  } catch (error) {
    const flags = flagsFrom(error, '读取流程待办失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

function openDecide(task: TaskRow) {
  decideTarget.value = task
  decideReason.value = ''
  signerInput.value = ''
  decideOpen.value = true
}

async function decide(decision: 'approved' | 'rejected') {
  const task = decideTarget.value
  if (!task) return
  busyId.value = task.id
  try {
    await client.post(`/workflows/tasks/${task.id}/decide`, {
      decision,
      reason: decideReason.value,
      signer: signerInput.value.trim(),
    })
    notify.ok(decision === 'approved' ? '已通过' : '已拒绝')
    decideOpen.value = false
    await load()
  } catch (error) {
    notify.error(apiError(error, '提交决定失败'))
  } finally {
    busyId.value = ''
  }
}

async function addSigner(task: TaskRow) {
  const signer = window.prompt('加签给谁？填写用户标识')
  if (!signer) return
  busyId.value = task.id
  try {
    await client.post(`/workflows/tasks/${task.id}/signoff`, {
      action: 'add_signer',
      signer: signer.trim(),
    })
    notify.ok(`已加签：${signer}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '加签失败'))
  } finally {
    busyId.value = ''
  }
}

async function escalate(task: TaskRow) {
  const target = window.prompt('升级给谁？填写用户标识')
  if (!target) return
  busyId.value = task.id
  try {
    await client.post(`/workflows/tasks/${task.id}/escalate`, {
      to_user: target.trim(),
      reason: '超时升级',
    })
    notify.ok(`已升级给 ${target}`)
    await load()
  } catch (error) {
    notify.error(apiError(error, '升级失败'))
  } finally {
    busyId.value = ''
  }
}

async function remind(task: TaskRow) {
  busyId.value = task.id
  try {
    await client.post(`/workflows/tasks/${task.id}/remind`, {
      channel: 'inbox',
      detail: '请尽快处理',
    })
    notify.ok('已催办')
  } catch (error) {
    notify.error(apiError(error, '催办失败'))
  } finally {
    busyId.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="TASKS"
        title="流程待办"
        description="流程跑到人工节点会停在这里；处理后流程自动继续，拒绝则终止并留痕。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" :loading="loading" @click="load">刷新</LButton>
        </template>
      </PageHeader>

      <LSegmented v-model="filter" :options="filters" size="sm" mode="filter" label="任务筛选" @update:model-value="load" />

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="4"
        context="WorkflowTasks"
        @retry="load"
        @refresh="load"
      />
      <LEmpty
        v-else-if="visible.length === 0"
        title="没有待处理的流程任务"
        hint="流程跑到人工节点时会出现在这里。"
      />

      <ul v-else class="tasks">
        <li v-for="task in visible" :key="task.id" class="task">
          <div class="task__main">
            <div class="task__head">
              <b>{{ task.title }}</b>
              <span class="state-cell">
                <i :class="['dot', `is-${task.status}`]" aria-hidden="true" />
                {{ STATUS_LABEL[task.status] ?? task.status }}
              </span>
              <span class="meta">{{ MODE_LABEL[task.mode] ?? task.mode }}</span>
            </div>
            <p class="task__meta">
              节点 {{ task.node_key }} · 处理人 {{ task.assignees.join('、') }} ·
              创建 {{ when(task.created_at) }}
              <template v-if="task.escalated_to"> · 已升级给 {{ task.escalated_to }}</template>
            </p>
            <p v-if="task.payload?.input" class="task__input">上游产出：{{ task.payload.input }}</p>
            <p v-if="task.signoffs.length" class="task__signs">
              已签 {{ task.signoffs.length }} 人：
              <span v-for="sign in task.signoffs" :key="sign.signer + sign.at">
                {{ sign.signer }}（{{ sign.decision === 'approved' ? '通过' : '拒绝' }}）
              </span>
            </p>
          </div>
          <div class="task__acts">
            <template v-if="task.status === 'pending' || task.status === 'escalated'">
              <LButton size="sm" variant="solid" @click="openDecide(task)">处理</LButton>
              <LButton size="sm" variant="plain" :loading="busyId === task.id" @click="addSigner(task)">加签</LButton>
              <LButton size="sm" variant="plain" @click="escalate(task)">升级</LButton>
              <LButton size="sm" variant="plain" @click="remind(task)">催办</LButton>
            </template>
            <span v-else class="task__done">
              {{ task.status === 'approved' ? '已通过' : '已拒绝' }}
              <template v-if="task.decision_reason"> · {{ task.decision_reason }}</template>
            </span>
          </div>
        </li>
      </ul>
    </div>

    <LDialog v-model="decideOpen" title="处理流程任务" :width="480">
      <p class="dialog__title">{{ decideTarget?.title }}</p>
      <LField label="以谁的身份签" hint="留空则用当前账号；会签时需填具体处理人">
        <LInput v-model="signerInput" placeholder="user_id（可留空）" />
      </LField>
      <LField label="意见">
        <LInput v-model="decideReason" placeholder="可选，会记入审计" />
      </LField>
      <template #footer>
        <LButton size="sm" variant="plain" @click="decideOpen = false">取消</LButton>
        <LButton size="sm" variant="danger" :loading="busyId === decideTarget?.id" @click="decide('rejected')">拒绝</LButton>
        <LButton size="sm" variant="solid" :loading="busyId === decideTarget?.id" @click="decide('approved')">通过</LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
.alert {
  padding: var(--sp-3) var(--sp-4);
  border-left: 3px solid var(--c-fault);
  background: var(--c-surface-2);
}

.tasks {
  margin: 0;
  padding: 0;
  list-style: none;
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.task {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-4);
  padding: var(--sp-4);
  border-bottom: 1px solid var(--c-line);
}

.task:last-child {
  border-bottom: 0;
}

.task__head {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}

.task__meta,
.task__input,
.task__signs {
  margin: 4px 0 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: 1.5;
}

.task__input {
  color: var(--c-text-dim);
}

.task__acts {
  display: flex;
  align-items: flex-start;
  gap: 4px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.task__done {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-text-mute);
}

.dot.is-pending {
  background: var(--c-warn);
}

.dot.is-escalated {
  background: var(--c-attention);
}

.dot.is-approved {
  background: var(--c-ok);
}

.dot.is-rejected {
  background: var(--c-fault);
}

.dialog__title {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-body);
  color: var(--c-text);
}
</style>
