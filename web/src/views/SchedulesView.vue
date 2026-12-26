<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDrawer from '@design/ui/LDrawer.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LTable from '@design/ui/LTable.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { checkCron } from '@/lib/cron'
import { useForm } from '@/lib/form'
import { num, when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface ScheduleRow {
  id: string
  name: string
  cron: string
  prompt: string
  agent_key: string
  enabled: boolean
  retries: number
  timeout_seconds: number
  next_run_at: string | null
  last_run_at: string | null
}

interface ScheduleRun {
  id: string
  attempt: number
  status: string
  executor: string
  error: string
  output: string
  created_at: string
}

const schedules = ref<ScheduleRow[]>([])
const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)
const createOpen = ref(false)
const runsOpen = ref(false)
const runs = ref<ScheduleRun[]>([])
const runsLoading = ref(false)
const activeName = ref('')
const runNowId = ref('')

const form = reactive({
  name: '',
  cron: '0 9 * * 1-5',
  prompt: '',
  retries: '1',
  timeout_seconds: '120',
})

const cronCheck = computed(() => checkCron(form.cron))
const scheduleForm = useForm()

const columns = [
  { key: 'name', title: '任务' },
  { key: 'cron', title: 'cron', width: '120px', mono: true },
  { key: 'next_run_at', title: '下次执行', width: '150px', mono: true },
  { key: 'last_run_at', title: '上次执行', width: '150px', mono: true },
  { key: 'enabled', title: '启用', width: '64px', align: 'right' as const },
  { key: 'actions', title: '', width: '150px', align: 'right' as const },
]

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<ScheduleRow[]>('/schedules')
    schedules.value = data
  } catch (err) {
    const flags = flagsFrom(err, '定时执行加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function createSchedule() {
  if (
    !scheduleForm.check(form, {
      name: [{ kind: 'required', label: '任务名称' }, { kind: 'length', max: 120 }],
      cron: [
        { kind: 'required', label: 'cron' },
        { kind: 'pattern', re: /^\s*\S+(\s+\S+){4}\s*$/, message: t('form.cronFormat') },
      ],
      prompt: [{ kind: 'required', label: '提示词' }, { kind: 'length', max: 4000 }],
      // 后端会静默夹取（0–5 次、5–900 秒），前端提前说清，避免「填了 30 秒却按 5 秒跑」
      retries: [{ kind: 'number', min: 0, max: 5, integer: true, message: t('form.retriesRange') }],
      timeout_seconds: [{ kind: 'number', min: 5, max: 900, integer: true, message: t('form.timeoutRange') }],
    })
  ) {
    return
  }
  if (!cronCheck.value.ok) {
    scheduleForm.errors.cron = cronCheck.value.message
    return
  }
  try {
    await client.post('/schedules', {
      name: form.name.trim(),
      cron: form.cron.trim(),
      prompt: form.prompt.trim(),
      agent_key: 'default',
      retries: Number(form.retries) || 0,
      timeout_seconds: Number(form.timeout_seconds) || 120,
    })
    notify.ok('已创建')
    scheduleForm.clear()
    createOpen.value = false
    form.name = ''
    form.prompt = ''
    await load()
  } catch (err) {
    if (!scheduleForm.accept(err)) notify.error(apiError(err, '创建失败'))
  }
}

async function toggle(row: ScheduleRow, enabled: boolean) {
  try {
    await client.patch(`/schedules/${row.id}`, { enabled })
    row.enabled = enabled
    await load()
  } catch (err) {
    notify.error(apiError(err, '更新失败'))
  }
}

async function runNow(row: ScheduleRow) {
  runNowId.value = row.id
  try {
    await client.post(`/schedules/${row.id}/run`, {}, { timeout: 180000 })
    notify.ok('已触发')
    await load()
    await openRuns(row)
  } catch (err) {
    notify.error(apiError(err, '触发失败'))
  } finally {
    runNowId.value = ''
  }
}

async function openRuns(row: ScheduleRow) {
  activeName.value = row.name
  runsOpen.value = true
  runsLoading.value = true
  try {
    const { data } = await client.get<ScheduleRun[]>(`/schedules/${row.id}/runs`)
    runs.value = data
  } catch (err) {
    notify.error(apiError(err, '执行历史加载失败'))
  } finally {
    runsLoading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="SCHEDULES"
        title="定时执行"
        description="按计划自动运行任务。下次执行时间由服务端计算，启用与停用都会留痕。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" @click="createOpen = true">新建任务</LButton>
        </template>
        <template #meta>
          <span class="meta">任务 {{ schedules.length }}</span>
          <span class="meta">启用 {{ schedules.filter((item) => item.enabled).length }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="定时执行"
        @retry="load"
        @refresh="load"
      />

      <LTable label="定时执行"
        :columns="columns"
        :rows="schedules as unknown as Record<string, unknown>[]"
        :loading="loading"
        empty="还没有定时执行。"
      >
        <template #cell-next_run_at="{ row }">
          {{ when((row as unknown as ScheduleRow).next_run_at) }}
        </template>
        <template #cell-last_run_at="{ row }">
          {{ when((row as unknown as ScheduleRow).last_run_at) }}
        </template>
        <template #cell-enabled="{ row }">
          <LSwitch
            :model-value="(row as unknown as ScheduleRow).enabled"
            @update:model-value="(value) => toggle(row as unknown as ScheduleRow, Boolean(value))"
          />
        </template>
        <template #cell-actions="{ row }">
          <LButton size="sm" variant="plain" @click="openRuns(row as unknown as ScheduleRow)">历史</LButton>
          <LButton
            size="sm"
            variant="outline"
            :loading="runNowId === (row as unknown as ScheduleRow).id"
            @click="runNow(row as unknown as ScheduleRow)"
          >
            立即执行
          </LButton>
        </template>
      </LTable>
    </div>

    <LDialog v-model="createOpen" title="新建定时执行" description="支持标准 5 段 cron：分 时 日 月 周。">
      <div class="stack">
        <LField label="名称" name="name" :error="scheduleForm.errors.name" required>
          <LInput v-model="form.name" placeholder="每日经营简报" />
        </LField>
        <LField
          label="cron"
          name="cron"
          required
          :error="scheduleForm.errors.cron || (form.cron && !cronCheck.ok ? cronCheck.message : '')"
          hint="例如 0 9 * * 1-5 表示工作日 09:00"
        >
          <LInput v-model="form.cron" mono placeholder="0 9 * * 1-5" />
        </LField>
        <p v-if="form.cron && cronCheck.ok" class="ok-hint">格式合法 · 共 {{ cronCheck.fields?.length }} 段</p>
        <LField label="提示词" name="prompt" :error="scheduleForm.errors.prompt" required>
          <LTextarea v-model="form.prompt" :rows="4" placeholder="每次触发时发送给 Agent 的内容" />
        </LField>
        <div class="two">
          <LField label="重试次数" name="retries" :error="scheduleForm.errors.retries">
            <LInput v-model="form.retries" mono />
          </LField>
          <LField label="超时（秒）" name="timeout_seconds" :error="scheduleForm.errors.timeout_seconds">
            <LInput v-model="form.timeout_seconds" mono />
          </LField>
        </div>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="createOpen = false">取消</LButton>
        <LButton variant="solid" :disabled="!cronCheck.ok" @click="createSchedule">创建</LButton>
      </template>
    </LDialog>

    <LDrawer v-model="runsOpen" title="执行历史" :description="activeName" :width="520">
      <LEmpty v-if="!runsLoading && runs.length === 0" compact title="还没有执行记录" />
      <ul v-else class="runs">
        <li v-for="item in runs" :key="item.id" class="runs__item">
          <header class="runs__head">
            <span class="state-cell">
              <LLamp :state="item.status === 'succeeded' ? 'ok' : item.status === 'failed' ? 'fault' : 'warn'" />
              {{ item.status }}
            </span>
            <span class="meta">第 {{ item.attempt }} 次</span>
            <span class="meta">{{ item.executor }}</span>
            <span class="meta">{{ when(item.created_at) }}</span>
          </header>
          <p v-if="item.error" class="runs__error" role="alert">{{ item.error }}</p>
          <p class="runs__out">{{ item.output || '—' }}</p>
        </li>
      </ul>
    </LDrawer>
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

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
}

.ok-hint {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-ok);
}

.runs {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.runs__item {
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.runs__head {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.runs__error {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-danger);
}

.runs__out {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
  word-break: break-word;
}

/* ---------- 深色科技主题适配 ---------- */
.runs__item,
.ok-hint {
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
}
</style>
