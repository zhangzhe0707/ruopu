<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LTable from '@design/ui/LTable.vue'
import LTabs from '@design/ui/LTabs.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import LStamp from '@design/ui/LStamp.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface SkillRow {
  id: string
  key: string
  name: string
  kind: string
  version: string
  description: string
  risk_level: string
  status: string
  enabled: boolean
}

interface ApprovalRow {
  id: string
  tool_call_id: string
  skill_key: string
  action: string
  status: string
  requested_by: string
  requested_at: string
  decided_by: string
  reason: string
}

const route = useRoute()
const router = useRouter()

const tab = ref('skills')
const skills = ref<SkillRow[]>([])
const approvals = ref<ApprovalRow[]>([])
const loading = ref(false)
const errorText = ref('')
const unknownError = ref(false)
const createOpen = ref(false)
const reason = ref('')
const skillForm = useForm()

const form = reactive({
  key: '',
  name: '',
  kind: 'tool',
  description: '',
  risk_level: 'low',
  handler: '',
})

const kindOptions = [
  { label: '工具 tool', value: 'tool' },
  { label: '技能 skill', value: 'skill' },
]

const riskOptions = [
  { label: '低风险', value: 'low' },
  { label: '高风险（需审批）', value: 'high' },
]

const handlerOptions = [
  { label: '回显处理器', value: 'echo' },
  { label: '知识检索处理器', value: 'knowledge.search' },
  { label: '脚本执行处理器（沙箱未启用时返回未执行）', value: 'sandbox.run' },
]

const skillColumns = [
  { key: 'key', title: '键', width: '150px', mono: true },
  { key: 'name', title: '名称' },
  { key: 'kind', title: '类型', width: '64px', mono: true },
  { key: 'risk_level', title: '风险', width: '68px' },
  { key: 'version', title: '版本', width: '68px', mono: true },
  { key: 'enabled', title: '启用', width: '68px', align: 'right' as const },
  { key: 'actions', title: '', width: '96px', align: 'right' as const },
]

const approvalColumns = [
  { key: 'skill_key', title: '工具', width: '160px', mono: true },
  { key: 'action', title: '动作' },
  { key: 'status', title: '状态', width: '96px' },
  { key: 'requested_at', title: '发起于', width: '140px', mono: true },
  { key: 'actions', title: '', width: '168px', align: 'right' as const },
]

const pendingCount = ref(0)

async function loadSkills() {
  try {
    const { data } = await client.get<SkillRow[]>('/skills')
    skills.value = data
  } catch (err) {
    const flags = flagsFrom(err, '技能列表加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  }
}

async function loadApprovals() {
  try {
    const { data } = await client.get<ApprovalRow[]>('/approvals', { params: { status: 'pending' } })
    approvals.value = data
    pendingCount.value = data.length
  } catch (err) {
    const flags = flagsFrom(err, '审批列表加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  }
}

async function loadAll() {
  loading.value = true
  errorText.value = ''
  await Promise.all([loadSkills(), loadApprovals()])
  loading.value = false
}

async function createSkill() {
  if (
    !skillForm.check(form, {
      key: [
        { kind: 'required', label: '键' },
        { kind: 'length', max: 80 },
        {
          kind: 'pattern',
          re: /^[A-Za-z0-9._-]+$/,
          message: t('form.keyFormat'),
        },
      ],
      name: [{ kind: 'length', max: 160 }],
      description: [{ kind: 'length', max: 600 }],
    })
  ) {
    return
  }
  try {
    await client.post('/skills', {
      key: form.key.trim(),
      name: form.name.trim() || form.key.trim(),
      kind: form.kind,
      description: form.description,
      risk_level: form.risk_level,
      handler: form.handler,
      version: '0.1.0',
      input_schema: {},
    })
    notify.ok('已注册')
    skillForm.clear()
    createOpen.value = false
    form.key = ''
    form.name = ''
    form.description = ''
    await loadSkills()
  } catch (err) {
    if (!skillForm.accept(err)) notify.error(apiError(err, '注册失败'))
  }
}

async function toggle(row: SkillRow, enabled: boolean) {
  try {
    await client.patch(`/skills/${row.key}`, { enabled })
    row.enabled = enabled
    notify.ok(enabled ? '已启用' : '已停用')
  } catch (err) {
    notify.error(apiError(err, '更新失败'))
  }
}

async function invoke(row: SkillRow) {
  try {
    const { data } = await client.post<{ status: string; result?: unknown }>(`/skills/${row.key}/invoke`, {
      arguments: {},
    })
    if (data.status === 'pending_approval') {
      notify.info('该工具需要审批，已进入等你确认列表')
      await loadApprovals()
    } else {
      notify.ok(`调用完成：${JSON.stringify(data.result).slice(0, 120)}`)
    }
  } catch (err) {
    notify.error(apiError(err, '调用失败'))
  }
}

async function decide(row: ApprovalRow, status: 'approved' | 'rejected') {
  try {
    await client.post(`/approvals/${row.id}/decision`, { status, reason: reason.value })
    notify.ok(status === 'approved' ? '已批准' : '已拒绝')
    reason.value = ''
    await Promise.all([loadApprovals(), loadSkills()])
  } catch (err) {
    notify.error(apiError(err, '审批提交失败'))
  }
}

watch(
  () => route.query.tab,
  (value) => {
    if (value === 'approvals') tab.value = 'approvals'
  },
)

onMounted(async () => {
  await loadAll()
  if (route.query.tab === 'approvals') {
    tab.value = 'approvals'
    void router.replace({ path: '/skills' })
  }
})
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="CAPABILITIES"
        title="能力"
        description="这里决定 Agent 能做什么；高风险动作会先等你确认，过程都会被记录。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="loadAll">刷新</LButton>
          <LButton size="sm" variant="solid" @click="createOpen = true">注册工具</LButton>
        </template>
        <template #meta>
          <span class="meta">工具 {{ skills.length }}</span>
          <span class="meta">等你确认 {{ pendingCount }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="能力列表"
        @retry="loadAll"
        @refresh="loadAll"
      />

      <LTabs
        v-model="tab"
        :items="[
          { key: 'skills', label: '注册表', hint: String(skills.length) },
          { key: 'approvals', label: '等你确认', hint: String(pendingCount) },
        ]"
      >
        <template #skills>
          <LTable label="工具注册表"
            :columns="skillColumns"
            :rows="skills as unknown as Record<string, unknown>[]"
            :loading="loading"
            empty="还没有注册工具。"
          >
            <template #cell-risk_level="{ row }">
              <span class="state-cell">
                <LLamp :state="(row as unknown as SkillRow).risk_level === 'high' ? 'warn' : 'ok'" />
                {{ (row as unknown as SkillRow).risk_level }}
              </span>
            </template>
            <template #cell-enabled="{ row }">
              <LSwitch
                :model-value="(row as unknown as SkillRow).enabled"
                @update:model-value="(value) => toggle(row as unknown as SkillRow, Boolean(value))"
              />
            </template>
            <template #cell-actions="{ row }">
              <LButton size="sm" variant="plain" @click="invoke(row as unknown as SkillRow)">调用</LButton>
            </template>
          </LTable>
        </template>

        <template #approvals>
          <div class="approve-bar">
            <LField label="审批备注" inline>
              <LInput v-model="reason" placeholder="可填写理由，写入操作记录" size="sm" />
            </LField>
          </div>
          <LEmpty v-if="!loading && approvals.length === 0" compact title="没有等你确认调用" hint="高风险工具被调用时会出现在这里。" />
          <LTable label="待确认的工具调用"
            v-else
            :columns="approvalColumns"
            :rows="approvals as unknown as Record<string, unknown>[]"
            :loading="loading"
          >
            <template #cell-status="{ row }">
              <span class="state-cell">
                <LStamp text="等你确认" />
                {{ (row as unknown as ApprovalRow).status }}
              </span>
            </template>
            <template #cell-requested_at="{ row }">
              {{ when((row as unknown as ApprovalRow).requested_at) }}
            </template>
            <template #cell-actions="{ row }">
            <LButton size="sm" variant="outline" @click="decide(row as unknown as ApprovalRow, 'approved')">批准</LButton>
              <LButton size="sm" variant="danger" @click="decide(row as unknown as ApprovalRow, 'rejected')">拒绝</LButton>
            </template>
          </LTable>
        </template>
      </LTabs>
    </div>

    <LDialog v-model="createOpen" title="注册工具" description="同名同版本会覆盖；高风险工具默认需要审批。">
      <div class="stack">
        <LField
          label="键"
          name="key"
          :error="skillForm.errors.key"
          required
          hint="调用时使用的唯一标识，例如 sandbox.run"
        >
          <LInput v-model="form.key" placeholder="team.report" mono />
        </LField>
        <LField label="名称" name="name" :error="skillForm.errors.name">
          <LInput v-model="form.name" placeholder="生成团队周报" />
        </LField>
        <LField label="类型">
          <LSelect v-model="form.kind" :options="kindOptions" />
        </LField>
        <LField label="风险等级">
          <LSelect v-model="form.risk_level" :options="riskOptions" />
        </LField>
        <LField label="处理器">
          <LSelect v-model="form.handler" :options="handlerOptions" />
        </LField>
        <LField label="说明" name="description" :error="skillForm.errors.description">
          <LTextarea v-model="form.description" :rows="3" placeholder="用途、输入与副作用" />
        </LField>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="createOpen = false">取消</LButton>
        <LButton variant="solid" @click="createSkill">注册</LButton>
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

.approve-bar {
  max-width: 420px;
  margin-bottom: var(--sp-4);
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

/* ---------- 深色科技主题适配 ---------- */
.approve-bar {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}
</style>
