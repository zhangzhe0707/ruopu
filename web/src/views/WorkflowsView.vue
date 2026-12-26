<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDrawer from '@design/ui/LDrawer.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LTable from '@design/ui/LTable.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { client, apiError } from '@/api/client'
import { focusField, useForm } from '@/lib/form'
import { flagsFrom } from '@/lib/asyncState'
import { when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface Step {
  key: string
  agent_key: string
  instruction: string
}

interface WorkflowRow {
  id: string
  name: string
  mode: string
  step_count: number
  steps: Step[]
  enabled: boolean
  created_at: string
}

interface RunRow {
  id: string
  workflow_id: string
  status: string
  error: string
  artifacts: { node_key: string; status: string; output: string; executor: string; error: string }[]
  created_at: string
  finished_at: string | null
}

const workflows = ref<WorkflowRow[]>([])
const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)

const createOpen = ref(false)
const runsOpen = ref(false)
const runsLoading = ref(false)
const runs = ref<RunRow[]>([])
const activeWorkflow = ref<WorkflowRow | null>(null)
const runInput = ref('')
const runningId = ref('')

const mode = ref('sequential')
const form = reactive({ name: '' })
const flowForm = useForm()
/** 节点级错误：按行序号索引，随节点增删自动失效 */
const stepErrors = ref<Record<number, string>>({})
const steps = ref<Step[]>([
  { key: 'step-1', agent_key: 'default', instruction: '' },
])

const modeOptions = [
  { label: '串行 sequ…', value: 'sequential' },
  { label: '并行 parallel', value: 'parallel' },
  { label: '主管 supervisor', value: 'supervisor' },
]

const modeLabel = (value: string) => {
  if (value === 'parallel') return '并行'
  if (value === 'supervisor') return '主管'
  return '串行'
}

const modeHint = computed(() => {
  if (mode.value === 'parallel') return '所有节点同时执行，互不依赖，收集各自产出。'
  if (mode.value === 'supervisor') return '先规划，再执行，最后复核；前一节点产出会注入后一节点。'
  return '节点按顺序执行，上一节点产出注入下一节点提示。'
})

const columns = [
  { key: 'name', title: '流程' },
  { key: 'mode', title: '拓扑', width: '76px' },
  { key: 'step_count', title: '节点', width: '60px', align: 'right' as const, mono: true },
  { key: 'created_at', title: '创建于', width: '140px', mono: true },
  { key: 'actions', title: '', width: '176px', align: 'right' as const },
]

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<WorkflowRow[]>('/workflows')
    workflows.value = data
  } catch (err) {
    const flags = flagsFrom(err, '工作流列表加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

function addStep() {
  steps.value.push({ key: `step-${steps.value.length + 1}`, agent_key: 'default', instruction: '' })
}

function removeStep(index: number) {
  if (steps.value.length <= 1) return
  steps.value.splice(index, 1)
}

async function createWorkflow() {
  flowForm.clear()
  stepErrors.value = {}
  if (!flowForm.check(form, { name: [{ kind: 'required', label: '流程名称' }, { kind: 'length', max: 120 }] })) {
    return
  }
  const name = form.name.trim()
  // 节点指令同样是必填，但它的错误要挂在对应节点上，而不是弹一条全局提示
  const next: Record<number, string> = {}
  steps.value.forEach((step, index) => {
    if (!step.instruction.trim()) next[index] = t('form.stepInstruction')
  })
  stepErrors.value = next
  const firstBad = Object.keys(next)[0]
  if (firstBad !== undefined) {
    focusField(`step-${firstBad}`)
    return
  }
  try {
    await client.post('/workflows', {
      name,
      mode: mode.value,
      steps: steps.value.map((step, index) => ({
        key: step.key.trim() || `step-${index + 1}`,
        agent_key: step.agent_key || 'default',
        instruction: step.instruction.trim(),
      })),
    })
    notify.ok('流程已创建')
    createOpen.value = false
    form.name = ''
    steps.value = [{ key: 'step-1', agent_key: 'default', instruction: '' }]
    await load()
  } catch (err) {
    notify.error(apiError(err, '创建失败'))
  }
}

async function run(row: WorkflowRow) {
  runningId.value = row.id
  try {
    await client.post(`/workflows/${row.id}/run`, { input: runInput.value }, { timeout: 180000 })
    notify.ok('已执行')
    await openRuns(row)
  } catch (err) {
    notify.error(apiError(err, '执行失败'))
  } finally {
    runningId.value = ''
  }
}

async function openRuns(row: WorkflowRow) {
  activeWorkflow.value = row
  runsOpen.value = true
  runsLoading.value = true
  try {
    const { data } = await client.get<RunRow[]>(`/workflows/${row.id}/runs`)
    runs.value = data
  } catch (err) {
    notify.error(apiError(err, '执行记录加载失败'))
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
        kicker="WORKFLOWS"
        title="工作流"
        description="把多步任务串起来：串行依次执行、并行同时跑、主管先规划再汇总。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" @click="createOpen = true">新建流程</LButton>
        </template>
        <template #meta>
          <span class="meta">流程 {{ workflows.length }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="Workflows"
        @retry="load"
        @refresh="load"
      />

      <div class="runbar">
        <LField label="运行输入" inline>
          <LInput v-model="runInput" placeholder="传给流程的初始输入，可留空" size="sm" />
        </LField>
      </div>

      <LTable label="工作流"
        :columns="columns"
        :rows="workflows as unknown as Record<string, unknown>[]"
        :loading="loading"
        empty="还没有工作流流程。"
      >
        <template #cell-mode="{ row }">
              <span class="is-mono">{{ modeLabel((row as unknown as WorkflowRow).mode) }}</span>
        </template>
        <template #cell-created_at="{ row }">
          {{ when((row as unknown as WorkflowRow).created_at) }}
        </template>
        <template #cell-actions="{ row }">
          <LButton size="sm" variant="plain" @click="openRuns(row as unknown as WorkflowRow)">记录</LButton>
          <LButton
            size="sm"
            variant="outline"
            :loading="runningId === (row as unknown as WorkflowRow).id"
            @click="run(row as unknown as WorkflowRow)"
          >
            运行
          </LButton>
        </template>
      </LTable>
    </div>

    <LDialog v-model="createOpen" title="新建流程" description="至少一个节点；节点产出发给下游。" :width="620">
      <div class="stack">
        <LField label="名称" name="name" :error="flowForm.errors.name" required>
          <LInput v-model="form.name" placeholder="季度经营分析" />
        </LField>
        <LField label="拓扑" :hint="modeHint">
          <LSegmented v-model="mode" :options="modeOptions" />
        </LField>
        <div class="steps">
          <div
            v-for="(step, index) in steps"
            :key="index"
            class="steps__row"
            :data-field="`step-${index}`"
          >
            <div class="steps__head">
              <span class="meta">节点 {{ index + 1 }}</span>
              <LInput v-model="step.key" size="sm" placeholder="key" mono class="steps__key" />
              <LButton v-if="steps.length > 1" size="sm" variant="plain" @click="removeStep(index)">移除</LButton>
            </div>
            <LTextarea
              v-model="step.instruction"
              :rows="2"
              :invalid="Boolean(stepErrors[index])"
              placeholder="该节点的指令"
            />
            <p v-if="stepErrors[index]" class="steps__error" role="alert">{{ stepErrors[index] }}</p>
          </div>
          <LButton size="sm" variant="ghost" @click="addStep">添加节点</LButton>
        </div>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="createOpen = false">取消</LButton>
        <LButton variant="solid" @click="createWorkflow">创建</LButton>
      </template>
    </LDialog>

    <LDrawer v-model="runsOpen" title="执行记录" :description="activeWorkflow?.name" :width="520">
      <LEmpty v-if="!runsLoading && runs.length === 0" compact title="还没有执行记录" />
      <div v-else class="runs">
        <article v-for="runRow in runs" :key="runRow.id" class="runs__item">
          <header class="runs__head">
            <span class="state-cell">
              <LLamp :state="runRow.status === 'succeeded' ? 'ok' : runRow.status === 'failed' ? 'fault' : 'warn'" />
              {{ runRow.status }}
            </span>
            <span class="meta">{{ when(runRow.created_at) }}</span>
            <span class="meta">{{ runRow.artifacts.length }} 节点</span>
          </header>
          <p v-if="runRow.error" class="runs__error" role="alert">{{ runRow.error }}</p>
          <ul class="runs__nodes">
            <li v-for="(node, index) in runRow.artifacts" :key="`${runRow.id}-${index}`">
              <span class="runs__key is-mono">{{ node.node_key }}</span>
              <span class="state-cell">
                <LLamp :state="node.status === 'succeeded' ? 'ok' : 'fault'" />
                {{ node.status }}
              </span>
              <span class="meta">{{ node.executor }}</span>
              <p class="runs__out">{{ node.error || node.output }}</p>
            </li>
          </ul>
        </article>
      </div>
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

.runbar {
  max-width: 460px;
  margin-bottom: var(--sp-4);
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.steps {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.steps__row {
  padding: var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.steps__error {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-danger);
}

.steps__head {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-bottom: var(--sp-2);
}

.steps__key {
  width: 150px;
}

.runs {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.runs__item {
  padding: var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.runs__head {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  margin-bottom: var(--sp-3);
}

.runs__error {
  font-size: var(--fs-meta);
  color: var(--c-danger);
  margin-bottom: var(--sp-3);
}

.runs__nodes {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.runs__nodes li {
  display: grid;
  grid-template-columns: 90px auto 1fr;
  gap: var(--sp-3);
  align-items: baseline;
  padding-top: var(--sp-2);
  border-top: 1px solid var(--c-line);
}

.runs__key {
  font-size: var(--fs-meta);
  color: var(--c-accent);
}

.runs__out {
  grid-column: 1 / -1;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
  word-break: break-word;
}

/* ---------- 深色科技主题适配 ---------- */
.runbar,
.runs__item,
.steps__row {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}
</style>
