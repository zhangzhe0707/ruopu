<script setup lang="ts">
/** 多智能体协同：智能体定义、计划拆解、并行分派、冲突裁决与协同指标。 */
import { computed, onMounted, reactive, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LTable from '@design/ui/LTable.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { focusField, useForm } from '@/lib/form'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface AgentRow {
  key: string
  name: string
  role: string
  description: string
  system_prompt: string
  tools: string[]
  status: string
}

interface PlanStep {
  key: string
  title: string
  agent_key: string
  instruction: string
  depends_on: string[]
}

interface Assignment {
  step_key: string
  title: string
  agent_key: string
  parallel_group: number
  status: string
  output: string
  error: string
  duration_ms: number
}

interface ConflictRow {
  id: string
  run_id: string
  topic: string
  positions: { step?: string; agent?: string; claim?: string }[]
  status: string
  resolution: string
}

interface MetricRow {
  agent_key: string
  tasks: number
  succeeded: number
  failed: number
  handoffs: number
  conflicts: number
  avg_duration_ms: number
  success_rate: number
}

const agents = ref<AgentRow[]>([])
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)

const createOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const form = reactive({ key: '', name: '', role: '', system_prompt: '', tools: '', status: 'active' })
const agentEditor = useForm()
const planEditor = useForm()
/** 计划里的步骤级错误：按行序号索引，选完智能体即消失 */
const stepErrors = ref<Record<number, string>>({})

const goal = ref('写一份合同摘要并交叉复核')
const steps = ref<PlanStep[]>([
  { key: 'draft', title: '起草', agent_key: '', instruction: '写一句合同摘要', depends_on: [] },
])
const planId = ref('')
const runId = ref('')
const running = ref(false)
const assignments = ref<Assignment[]>([])
const metrics = ref<MetricRow[]>([])
const conflicts = ref<ConflictRow[]>([])
const runSummary = ref('')

const agentOptions = computed(() =>
  agents.value.map((item) => ({ value: item.key, label: `${item.name}（${item.key}）` })),
)

const columns = [
  { key: 'name', title: '智能体', grow: true },
  { key: 'role', title: '职责', width: '140px' },
  { key: 'tools', title: '工具', width: '120px' },
  { key: 'status', title: '状态', width: '96px' },
]

async function loadAgents() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<AgentRow[]>('/agents')
    agents.value = data
    if (!steps.value[0].agent_key && data.length) steps.value[0].agent_key = data[0].key
  } catch (error) {
    const flags = flagsFrom(error, '读取智能体失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function createAgent() {
  // 标识会作为 agent_key 被写进计划步骤，格式与其它 key 同口径
  if (
    !agentEditor.check(form, {
      key: [
        { kind: 'required', label: '标识' },
        { kind: 'length', max: 60 },
        { kind: 'pattern', re: /^[a-z][a-z0-9._-]*$/, message: t('form.agentKeyFormat') },
      ],
      name: [{ kind: 'required', label: '名称' }, { kind: 'length', max: 80 }],
      system_prompt: [{ kind: 'length', max: 4000 }],
    })
  ) {
    formError.value = ''
    return
  }
  saving.value = true
  formError.value = ''
  try {
    await client.post('/agents', {
      key: form.key.trim(),
      name: form.name.trim(),
      role: form.role.trim(),
      system_prompt: form.system_prompt,
      tools: form.tools
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
      status: form.status,
    })
    createOpen.value = false
    notify.ok('智能体已创建')
    Object.assign(form, { key: '', name: '', role: '', system_prompt: '', tools: '', status: 'active' })
    await loadAgents()
  } catch (error) {
    if (!agentEditor.accept(error)) formError.value = apiError(error, '创建失败')
  } finally {
    saving.value = false
  }
}

function addStep() {
  const index = steps.value.length + 1
  steps.value.push({
    key: `step_${index}`,
    title: `步骤 ${index}`,
    agent_key: agents.value[0]?.key ?? '',
    instruction: '',
    depends_on: [],
  })
}

function removeStep(index: number) {
  steps.value.splice(index, 1)
}

async function createAndRun() {
  if (!goalsValid()) return
  running.value = true
  runSummary.value = ''
  try {
    const { data: plan } = await client.post<{ id: string }>('/agents/plans', {
      goal: goal.value,
      steps: steps.value.map((step) => ({
        key: step.key,
        title: step.title,
        agent_key: step.agent_key,
        instruction: step.instruction || step.title,
        depends_on: step.depends_on,
      })),
    })
    planId.value = plan.id
    const { data: run } = await client.post(`/agents/plans/${plan.id}/run`, {
      input: goal.value,
    })
    runId.value = run.run_id
    runSummary.value = run.summary
    assignments.value = run.assignments ?? []
    await loadRunPanels()
    notify.ok(`计划已执行：${run.summary}`)
  } catch (error) {
    notify.error(apiError(error, '执行计划失败'))
  } finally {
    running.value = false
  }
}

function goalsValid(): boolean {
  planEditor.clear()
  stepErrors.value = {}
  if (!planEditor.check({ goal: goal.value }, { goal: [{ kind: 'required', label: '目标' }] })) {
    return false
  }
  // 步骤缺少智能体不是全局问题：挂在对应步骤上，用户直接看得到是哪一步
  const next: Record<number, string> = {}
  steps.value.forEach((step, index) => {
    if (!step.agent_key) next[index] = t('form.stepAgent')
  })
  stepErrors.value = next
  const firstBad = Object.keys(next)[0]
  if (firstBad !== undefined) {
    focusField(`step-${firstBad}`)
    return false
  }
  return true
}

async function loadRunPanels() {
  if (!runId.value) return
  const [metricRes, conflictRes] = await Promise.all([
    client.get(`/agents/runs/${runId.value}/metrics`),
    client.get('/agents/conflicts', { params: { status: 'open' } }),
  ])
  metrics.value = metricRes.data.agents ?? []
  conflicts.value = (conflictRes.data ?? []).filter(
    (item: ConflictRow) => item.run_id === runId.value,
  )
}

async function resolveConflict(row: ConflictRow) {
  const answer = window.prompt(`裁决「${row.topic}」：采纳哪一方？说明依据`)
  if (!answer) return
  try {
    await client.post(`/agents/conflicts/${row.id}/resolve`, { resolution: answer })
    notify.ok('已裁决')
    await loadRunPanels()
  } catch (error) {
    notify.error(apiError(error, '裁决失败'))
  }
}

async function takeover() {
  if (!runId.value) return
  try {
    const { data } = await client.post(`/agents/runs/${runId.value}/takeover`, {
      action: 'take',
      reason: '结果需要人工确认',
    })
    notify.ok(`已由 ${data.operator} 接管`)
  } catch (error) {
    notify.error(apiError(error, '接管失败'))
  }
}

onMounted(loadAgents)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="AGENTS"
        title="智能体"
        description="给每个角色一段设定与工具白名单；把目标拆成分派，同层并行执行，冲突由人裁决。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" :loading="loading" @click="loadAgents">刷新</LButton>
          <LButton size="sm" variant="solid" @click="createOpen = true">新建智能体</LButton>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="3"
        context="Agents"
        @retry="loadAgents"
        @refresh="loadAgents"
      />
      <LEmpty
        v-else-if="agents.length === 0"
        title="还没有智能体"
        hint="先建一个写作与一个审阅智能体，就能拼出交叉复核的协作。"
      >
        <LButton size="sm" variant="solid" @click="createOpen = true">新建智能体</LButton>
      </LEmpty>

      <LTable label="智能体" v-else :columns="columns" :rows="agents as unknown as Record<string, unknown>[]">
        <template #cell-name="{ row }">
          <div class="name">
            <span>{{ (row as unknown as AgentRow).name }}</span>
            <span class="sub mono">{{ (row as unknown as AgentRow).key }}</span>
          </div>
        </template>
        <template #cell-tools="{ row }">
          {{ ((row as unknown as AgentRow).tools || []).length }} 个
        </template>
        <template #cell-status="{ row }">
          <span class="state-cell">
            <i :class="['dot', (row as unknown as AgentRow).status]" aria-hidden="true" />
            {{ (row as unknown as AgentRow).status === 'active' ? '启用' : '停用' }}
          </span>
        </template>
      </LTable>

      <section class="plan">
        <div class="plan__head">
          <h2>协作计划</h2>
          <span class="sub">同层步骤并行，跨层等待上游交接</span>
        </div>
        <LField label="目标" name="goal" :error="planEditor.errors.goal" required>
          <LInput v-model="goal" placeholder="要让这组智能体一起完成什么" />
        </LField>

        <div class="steps">
          <div v-for="(step, index) in steps" :key="index" class="step" :data-field="`step-${index}`">
            <div class="step__row" :class="{ 'step__row--invalid': stepErrors[index] }">
              <LInput v-model="step.key" :aria-label="`第 ${index + 1} 步的标识`" placeholder="步骤标识" mono />
              <LInput v-model="step.title" :aria-label="`第 ${index + 1} 步的标题`" placeholder="标题" />
              <LSelect
                v-model="step.agent_key"
                :options="agentOptions"
                :aria-label="`第 ${index + 1} 步的智能体`"
                placeholder="智能体"
              />
              <LInput
                :model-value="step.depends_on.join(',')"
                :aria-label="`第 ${index + 1} 步的依赖步骤`"
                placeholder="依赖步骤，逗号分隔"
                @update:model-value="step.depends_on = $event.split(',').map((x) => x.trim()).filter(Boolean)"
              />
              <LButton size="sm" variant="plain" @click="removeStep(index)">移除</LButton>
            </div>
            <p v-if="stepErrors[index]" class="step__err" role="alert">{{ stepErrors[index] }}</p>
            <LTextarea
              v-model="step.instruction"
              :rows="2"
              :aria-label="`第 ${index + 1} 步的说明`"
              placeholder="这一步要做什么"
            />
          </div>
        </div>

        <div class="plan__acts">
          <LButton size="sm" variant="outline" @click="addStep">加一步</LButton>
          <LButton size="sm" variant="solid" :loading="running" @click="createAndRun">创建并运行</LButton>
          <span v-if="runSummary" class="sub">{{ runSummary }}</span>
        </div>

        <template v-if="assignments.length">
          <h3 class="plan__sub">分派结果</h3>
          <ul class="assignments">
            <li v-for="item in assignments" :key="item.step_key">
              <span class="state-cell">
                <i :class="['dot', item.status === 'succeeded' ? 'active' : item.status === 'failed' ? 'failed' : 'pending']" aria-hidden="true" />
                {{ item.status }}
              </span>
              <b>{{ item.title }}</b>
              <span class="sub">{{ item.agent_key }} · 第 {{ item.parallel_group + 1 }} 层 · {{ item.duration_ms }}ms</span>
              <p v-if="item.output" class="out">{{ item.output }}</p>
              <p v-if="item.error" class="err">{{ item.error }}</p>
            </li>
          </ul>
        </template>

        <template v-if="metrics.length">
          <h3 class="plan__sub">协同指标</h3>
          <table class="metrics">
            <thead>
              <tr><th scope="col">智能体</th><th scope="col">任务</th><th scope="col">成功</th><th scope="col">失败</th><th scope="col">交接</th><th scope="col">冲突</th><th scope="col">成功</th><th scope="col">平均耗时</th></tr>
            </thead>
            <tbody>
              <tr v-for="row in metrics" :key="row.agent_key">
                <td class="mono">{{ row.agent_key }}</td>
                <td>{{ row.tasks }}</td>
                <td>{{ row.succeeded }}</td>
                <td>{{ row.failed }}</td>
                <td>{{ row.handoffs }}</td>
                <td>{{ row.conflicts }}</td>
                <td>{{ Math.round(row.success_rate * 100) }}%</td>
                <td>{{ Math.round(row.avg_duration_ms) }}ms</td>
              </tr>
            </tbody>
          </table>
          <LButton size="sm" variant="plain" @click="takeover">人工接管本运行</LButton>
        </template>

        <template v-if="conflicts.length">
          <h3 class="plan__sub">待裁决冲突</h3>
          <ul class="conflicts">
            <li v-for="row in conflicts" :key="row.id">
              <b>{{ row.topic }}</b>
              <span class="sub">
                {{ row.positions.map((item) => `${item.agent || item.step}=${item.claim}`).join(' / ') }}
              </span>
              <LButton size="sm" variant="outline" @click="resolveConflict(row)">裁决</LButton>
            </li>
          </ul>
        </template>
      </section>
    </div>

    <LDialog v-model="createOpen" title="新建智能体" :width="520">
      <p v-if="formError" class="alert" role="alert">{{ formError }}</p>
      <div class="two">
        <LField label="标识" name="key" :error="agentEditor.errors.key" required hint="小写字母开头，用作 agent_key">
          <LInput v-model="form.key" placeholder="writer" mono />
        </LField>
        <LField label="名称" name="name" :error="agentEditor.errors.name" required>
          <LInput v-model="form.name" placeholder="写作" />
        </LField>
      </div>
      <LField label="职责">
        <LInput v-model="form.role" placeholder="起草与润色" />
      </LField>
      <LField label="系统设定" name="system_prompt" :error="agentEditor.errors.system_prompt" hint="每次分派都会带上这段设定">
        <LTextarea v-model="form.system_prompt" :rows="4" />
      </LField>
      <LField label="工具白名单" hint="逗号分隔，可留空">
        <LInput v-model="form.tools" placeholder="knowledge.search, echo" />
      </LField>
      <template #footer>
        <LButton size="sm" variant="plain" @click="createOpen = false">取消</LButton>
        <LButton size="sm" variant="solid" :loading="saving" @click="createAgent">创建</LButton>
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

.name {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sub {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-text-mute);
}

.dot.active {
  background: var(--c-ok);
}

.dot.failed {
  background: var(--c-fault);
}

.dot.pending {
  background: var(--c-warn);
}

.plan {
  margin-top: var(--sp-5);
  padding: var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.plan__head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  margin-bottom: var(--sp-3);
}

.plan__head h2 {
  margin: 0;
  font-size: var(--fs-body);
}

.plan__sub {
  margin: var(--sp-4) 0 var(--sp-2);
  font-size: var(--fs-sm);
}

.steps {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  margin-top: var(--sp-3);
}

.step {
  padding: var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
}

.step__row {
  display: grid;
  grid-template-columns: 120px 140px 170px minmax(0, 1fr) auto;
  gap: var(--sp-2);
  margin-bottom: var(--sp-2);
  align-items: center;
}

.step__row--invalid {
  outline: 1px solid var(--c-danger);
  outline-offset: 2px;
  border-radius: var(--r-1);
}

.step__err {
  margin-bottom: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-danger);
}

.plan__acts {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-top: var(--sp-3);
}

.assignments,
.conflicts {
  margin: 0;
  padding: 0;
  list-style: none;
}

.assignments li {
  padding: var(--sp-3) 0;
  border-bottom: 1px solid var(--c-line);
}

.assignments li:last-child {
  border-bottom: 0;
}

.out,
.err {
  margin: 4px 0 0;
  font-size: var(--fs-meta);
  line-height: 1.5;
  white-space: pre-wrap;
}

.out {
  color: var(--c-text-dim);
}

.err {
  color: var(--c-fault);
}

.metrics {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-meta);
}

.metrics th,
.metrics td {
  padding: 6px 8px;
  border-bottom: 1px solid var(--c-line);
  text-align: left;
}

.metrics th {
  color: var(--c-text-mute);
  font-weight: 500;
}

.conflicts li {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: 8px 0;
  border-bottom: 1px solid var(--c-line);
}

.two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}

@media (max-width: 900px) {
  .step__row {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
