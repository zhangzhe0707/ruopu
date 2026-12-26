<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import LTable from '@design/ui/LTable.vue'
import { apiError } from '@/api/client'
import { advanceStage, getProject, issueToken, revokeToken, rollbackStage, setChecklist } from '@/api/fde'
import { when } from '@/lib/format'
import {
  EVIDENCE_KINDS,
  STAGES,
  advanceBlockers,
  checklistStatusLabel,
  checklistTone,
  engineStageLabel,
  formatDuration,
  projectStatusLabel,
  projectTone,
  runKindLabel,
  runStatusTone,
  runView,
  stageLabel,
  timeline as buildTimeline,
  type FdeChecklist,
  type FdeEvidence,
  type FdeRun,
  type ProjectDetail,
} from '@/lib/fde'

const route = useRoute()
const router = useRouter()
const projectId = String(route.params.id ?? '')

const detail = ref<ProjectDetail | null>(null)
const loading = ref(true)
const errorText = ref('')
const busy = ref(false)

const advanceOpen = ref(false)
const advanceForm = reactive({ evidence_kind: 'deploy_log', evidence_ref: '', summary: '' })
const rollbackOpen = ref(false)
const rollbackForm = reactive({ stage: '', reason: '' })
const checklistOpen = ref(false)
const checklistForm = reactive({ key: '', title: '', status: 'done', evidence_ref: '', note: '' })
const tokenOpen = ref(false)
const tokenForm = reactive({ name: '现场实施', scopes: 'runs:write,evidence:write', expires_in_days: 30 })
const issued = ref<{ plaintext: string; first_command: string; notice: string } | null>(null)

const rows = computed(() => (detail.value ? buildTimeline(detail.value) : []))
const currentStage = computed(() => detail.value?.project.stage ?? '')
const blockers = computed(() =>
  detail.value ? advanceBlockers(detail.value, currentStage.value) : [],
)
const latestRun = computed<FdeRun | null>(() => detail.value?.runs[0] ?? null)
const latestView = computed(() => (latestRun.value ? runView(latestRun.value) : null))
const upgrades = computed(() =>
  (detail.value?.runs ?? []).filter((run) => run.kind === 'upgrade' || run.kind === 'patch'),
)
const stageChecklist = computed(() =>
  (detail.value?.checklist ?? []).filter((item) => item.stage === currentStage.value),
)

const runColumns = [
  { key: 'kind', title: '类型', width: '80px' },
  { key: 'status', title: '结果', width: '110px' },
  { key: 'current_stage', title: '阶段', width: '100px' },
  { key: 'duration_ms', title: '耗时', width: '90px', mono: true },
  { key: 'exit_code', title: '退出码', width: '80px', mono: true },
  { key: 'started_at', title: '开始', width: '120px', mono: true },
]

const checklistColumns = [
  { key: 'title', title: '检查项', grow: true },
  { key: 'required', title: '必检', width: '70px' },
  { key: 'status', title: '状态', width: '110px' },
  { key: 'evidence_ref', title: '证据', width: '180px' },
]

const evidenceColumns = [
  { key: 'kind', title: '类型', width: '120px' },
  { key: 'filename', title: '文件', grow: true },
  { key: 'sha256', title: 'SHA256', width: '150px', mono: true },
  { key: 'created_at', title: '收到', width: '120px', mono: true },
]

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    detail.value = await getProject(projectId)
  } catch (err) {
    errorText.value = apiError(err, '项目详情读取失败')
  } finally {
    loading.value = false
  }
}

async function run(action: () => Promise<unknown>, success: string) {
  busy.value = true
  errorText.value = ''
  try {
    await action()
    await load()
    advanceOpen.value = false
    rollbackOpen.value = false
    checklistOpen.value = false
    void success
  } catch (err) {
    errorText.value = apiError(err, '操作失败')
  } finally {
    busy.value = false
  }
}

function openAdvance() {
  advanceForm.evidence_kind = 'deploy_log'
  advanceForm.evidence_ref = ''
  advanceForm.summary = ''
  advanceOpen.value = true
}

function submitAdvance() {
  void run(
    () =>
      advanceStage(projectId, {
        stage: currentStage.value,
        evidence_kind: advanceForm.evidence_kind,
        evidence_ref: advanceForm.evidence_ref.trim(),
        summary: advanceForm.summary.trim(),
      }),
    '阶段已推进',
  )
}

function openRollback() {
  rollbackForm.stage = currentStage.value
  rollbackForm.reason = ''
  rollbackOpen.value = true
}

function submitRollback() {
  void run(
    () => rollbackStage(projectId, { stage: rollbackForm.stage, reason: rollbackForm.reason.trim() }),
    '已回退并留痕',
  )
}

function openChecklist(item: FdeChecklist) {
  checklistForm.key = item.key
  checklistForm.title = item.title
  checklistForm.status = item.status === 'done' ? 'pending' : 'done'
  checklistForm.evidence_ref = item.evidence_ref
  checklistForm.note = item.note
  checklistOpen.value = true
}

function submitChecklist() {
  void run(
    () =>
      setChecklist(projectId, checklistForm.key, {
        status: checklistForm.status,
        evidence_ref: checklistForm.evidence_ref.trim(),
        note: checklistForm.note.trim(),
      }),
    '检查项已更新',
  )
}

function submitToken() {
  busy.value = true
  errorText.value = ''
  issueToken(projectId, { ...tokenForm })
    .then((data) => {
      issued.value = data
      void load()
    })
    .catch((err: unknown) => {
      errorText.value = apiError(err, '签发令牌失败')
    })
    .finally(() => {
      busy.value = false
    })
}

function revoke(id: string) {
  void run(() => revokeToken(projectId, id, '工作台吊销'), '令牌已吊销')
}

function copy(text: string) {
  void navigator.clipboard?.writeText(text)
}

onMounted(load)
</script>

<template>
  <div class="fde">
    <header class="head">
      <div>
        <button type="button" class="back" @click="router.push({ name: 'fde-projects' })">← 实施台账</button>
        <h1 class="head__title">
          {{ detail?.project.code || '读取中' }}
          <span class="head__customer">{{ detail?.project.customer_name }}</span>
        </h1>
        <p v-if="detail" class="head__meta">
          <span class="state-cell">
            <LLamp :state="projectTone(detail.project.status)" />
            {{ projectStatusLabel(detail.project.status) }}
          </span>
          <span>{{ detail.project.mode === 'saas' ? 'SaaS' : '私有化' }}</span>
          <span>当前阶段：{{ stageLabel(detail.project.stage) }}</span>
          <span v-if="detail.project.target_host">目标机：{{ detail.project.target_host }}</span>
          <span v-if="detail.project.owner">负责人：{{ detail.project.owner }}</span>
        </p>
      </div>
      <div class="head__actions">
        <LButton variant="outline" @click="load">刷新</LButton>
        <LButton variant="ghost" :disabled="busy" @click="openRollback">回退阶段</LButton>
        <LButton variant="solid" :disabled="busy || blockers.length > 0" @click="openAdvance">推进阶段</LButton>
      </div>
    </header>

    <p v-if="errorText" class="error">{{ errorText }}</p>

    <LSkeleton v-if="loading" :rows="8" />
    <template v-else-if="detail">
      <section class="panel">
        <h3 class="panel__title">六阶段时间轴</h3>
        <ol class="timeline">
          <li
            v-for="row in rows"
            :key="row.stage"
            class="timeline__row"
            :class="{ 'is-current': row.isCurrent }"
          >
            <LLamp :state="row.status === 'done' ? 'ok' : row.isCurrent ? 'live' : 'off'" />
            <span class="timeline__label">{{ row.label }}</span>
            <span class="timeline__meta">
              检查项 {{ row.checklist.done }}/{{ row.checklist.total }}
              <template v-if="row.checklist.pendingRequired">· 必检待办 {{ row.checklist.pendingRequired }}</template>
            </span>
            <span class="timeline__meta is-mono">{{ row.evidenceId ? `证据 ${row.evidenceId.slice(0, 10)}` : '无证据' }}</span>
            <span class="timeline__meta">{{ row.exitedAt ? when(row.exitedAt) : row.enteredAt ? when(row.enteredAt) : '—' }}</span>
          </li>
        </ol>
      </section>

      <section class="panel">
        <h3 class="panel__title">本阶段出口条件 · {{ stageLabel(currentStage) }}</h3>
        <p v-if="!blockers.length" class="ok-line">出口条件已满足，可以推进到下一阶段。</p>
        <ul v-else class="blockers">
          <li v-for="reason in blockers" :key="reason">{{ reason }}</li>
        </ul>
        <p class="hint">推进需要选择证据类型并填写引用；没有证据的推进会被服务端拒绝（422）。</p>
      </section>

      <section class="panel">
        <h3 class="panel__title">部署运行</h3>
        <div v-if="latestView" class="runview">
          <div>
            <span class="runview__k">当前阶段</span>
            <b>{{ latestView.currentStageLabel }}</b>
          </div>
          <div>
            <span class="runview__k">耗时</span>
            <b class="is-mono">{{ latestView.elapsed }}</b>
          </div>
          <div>
            <span class="runview__k">进度</span>
            <b class="is-mono">{{ latestView.done }}/{{ latestView.total }}</b>
          </div>
          <div v-if="latestView.blocker" class="runview__blocker">
            <span class="runview__k">卡点</span>
            <b>{{ latestView.blocker }}</b>
          </div>
        </div>
        <LEmpty v-else compact title="还没有部署运行" hint="用 CLI 执行 deploy 后，阶段与耗时会上报到台账。" />
        <LTable label="部署运行"
          v-if="detail.runs.length"
          :columns="runColumns"
          :rows="detail.runs as unknown as Record<string, unknown>[]"
          dense
        >
          <template #cell-kind="{ row }">{{ runKindLabel((row as unknown as FdeRun).kind) }}</template>
          <template #cell-status="{ row }">
            <span class="state-cell">
              <LLamp :state="runStatusTone((row as unknown as FdeRun).status)" />
              {{ (row as unknown as FdeRun).status }}
            </span>
          </template>
          <template #cell-current_stage="{ row }">{{ engineStageLabel((row as unknown as FdeRun).current_stage) }}</template>
          <template #cell-duration_ms="{ row }">{{ formatDuration((row as unknown as FdeRun).duration_ms) }}</template>
          <template #cell-exit_code="{ row }">{{ (row as unknown as FdeRun).exit_code ?? '—' }}</template>
          <template #cell-started_at="{ row }">{{ when((row as unknown as FdeRun).started_at) }}</template>
        </LTable>
      </section>

      <section class="panel">
        <h3 class="panel__title">检查项</h3>
        <LTable label="检查项"
          v-if="stageChecklist.length"
          :columns="checklistColumns"
          :rows="stageChecklist as unknown as Record<string, unknown>[]"
          dense
        >
          <template #cell-title="{ row }">
            <button type="button" class="link" @click="openChecklist(row as unknown as FdeChecklist)">
              {{ (row as unknown as FdeChecklist).title }}
            </button>
          </template>
          <template #cell-required="{ row }">{{ (row as unknown as FdeChecklist).required ? '必检' : '选检' }}</template>
          <template #cell-status="{ row }">
            <span class="state-cell">
              <LLamp :state="checklistTone((row as unknown as FdeChecklist).status)" />
              {{ checklistStatusLabel((row as unknown as FdeChecklist).status) }}
            </span>
          </template>
          <template #cell-evidence_ref="{ row }">
            <span class="is-mono">{{ (row as unknown as FdeChecklist).evidence_ref || '—' }}</span>
          </template>
        </LTable>
        <LEmpty v-else compact title="本阶段没有检查项" hint="阶段记录缺失时会这样，检查阶段是否被手工改过。" />
      </section>

      <section class="panel">
        <h3 class="panel__title">快照与回滚</h3>
        <LEmpty v-if="!detail.snapshots.length" compact title="还没有快照" hint="引擎在每个改动性阶段前自动生成快照。" />
        <ul v-else class="list">
          <li v-for="snap in detail.snapshots" :key="snap.id" class="list__row">
            <span class="is-mono">{{ snap.kind }}</span>
            <span class="is-mono">{{ snap.path }}</span>
            <span class="is-mono">{{ snap.manifest_sha256.slice(0, 12) }}</span>
            <span>{{ snap.restored_at ? `已回滚 ${when(snap.restored_at)}` : `建于 ${when(snap.created_at)}` }}</span>
          </li>
        </ul>
      </section>

      <section class="panel">
        <h3 class="panel__title">升级记录</h3>
        <LEmpty v-if="!upgrades.length" compact title="还没有升级记录" hint="升级会记录版本进出与耗时。" />
        <ul v-else class="list">
          <li v-for="item in upgrades" :key="item.id" class="list__row">
            <span>{{ runKindLabel(item.kind) }}</span>
            <span class="is-mono">{{ item.version_from || '—' }} → {{ item.version_to || '—' }}</span>
            <span>{{ item.status }}</span>
            <span class="is-mono">{{ formatDuration(item.duration_ms) }}</span>
          </li>
        </ul>
      </section>

      <section class="panel">
        <h3 class="panel__title">证据包</h3>
        <LEmpty v-if="!detail.evidence.length" compact title="还没有证据" hint="CLI 的 report 会上报证据，或导入离线证据包。" />
        <LTable label="证据包"
          v-else
          :columns="evidenceColumns"
          :rows="detail.evidence as unknown as Record<string, unknown>[]"
          dense
        >
          <template #cell-kind="{ row }">{{ (row as unknown as FdeEvidence).kind }}</template>
          <template #cell-filename="{ row }">{{ (row as unknown as FdeEvidence).filename || '—' }}</template>
          <template #cell-sha256="{ row }">{{ (row as unknown as FdeEvidence).sha256.slice(0, 16) }}…</template>
          <template #cell-created_at="{ row }">{{ when((row as unknown as FdeEvidence).created_at) }}</template>
        </LTable>
      </section>

      <section class="panel">
        <div class="panel__head">
          <h3 class="panel__title">实施令牌</h3>
          <LButton variant="outline" @click="tokenOpen = true">签发令牌</LButton>
        </div>
        <LEmpty v-if="!detail.tokens.length" compact title="还没有令牌" hint="签发后明文只显示一次，请立刻配置到目标机。" />
        <ul v-else class="list">
          <li v-for="token in detail.tokens" :key="token.id" class="list__row">
            <span>{{ token.name || '未命名' }}</span>
            <span class="is-mono">{{ token.prefix }}…</span>
            <span class="is-mono">{{ token.scopes.join(',') }}</span>
            <span>{{ token.status }}</span>
            <span>{{ token.expires_at ? `至 ${when(token.expires_at)}` : '长期' }}</span>
            <LButton
              v-if="token.status === 'active'"
              variant="ghost"
              size="sm"
              @click="revoke(token.id)"
            >
              吊销
            </LButton>
          </li>
        </ul>
      </section>
    </template>

    <LDialog v-model="advanceOpen" title="推进阶段" description="推进必须带上可核对的证据引用；服务端会校验。">
      <div class="form">
        <label class="form__row">
          <span>证据类型</span>
          <select v-model="advanceForm.evidence_kind" class="select">
            <option v-for="kind in EVIDENCE_KINDS" :key="kind.value" :value="kind.value">{{ kind.label }}</option>
          </select>
        </label>
        <label class="form__row">
          <span>证据引用</span>
          <LInput v-model="advanceForm.evidence_ref" placeholder="如 runs/20261127T104253 或证据 ID" />
        </label>
        <label class="form__row">
          <span>摘要</span>
          <LInput v-model="advanceForm.summary" placeholder="一句话说明这次推进依据" />
        </label>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="advanceOpen = false">取消</LButton>
        <LButton variant="solid" :loading="busy" @click="submitAdvance">确认推进</LButton>
      </template>
    </LDialog>

    <LDialog v-model="rollbackOpen" title="回退阶段" description="回退必须填写原因，会留痕在阶段记录上。">
      <div class="form">
        <label class="form__row">
          <span>回退到</span>
          <select v-model="rollbackForm.stage" class="select">
            <option v-for="key in STAGES" :key="key" :value="key">{{ stageLabel(key) }}</option>
          </select>
        </label>
        <label class="form__row">
          <span>原因</span>
          <LInput v-model="rollbackForm.reason" placeholder="如：客户改了网段，需要回退重配" />
        </label>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="rollbackOpen = false">取消</LButton>
        <LButton variant="danger" :loading="busy" @click="submitRollback">确认回退</LButton>
      </template>
    </LDialog>

    <LDialog v-model="checklistOpen" :title="`检查项 · ${checklistForm.title}`" description="标记完成需要证据引用；豁免需要写明原因。">
      <div class="form">
        <label class="form__row">
          <span>状态</span>
          <select v-model="checklistForm.status" class="select">
            <option value="done">已完成</option>
            <option value="waived">已豁免</option>
            <option value="pending">待办</option>
            <option value="failed">不通过</option>
          </select>
        </label>
        <label class="form__row">
          <span>证据引用</span>
          <LInput v-model="checklistForm.evidence_ref" placeholder="体检 JSON / 日志摘要 / 用例结果" />
        </label>
        <label class="form__row">
          <span>备注</span>
          <LInput v-model="checklistForm.note" placeholder="豁免原因或其他说明" />
        </label>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="checklistOpen = false">取消</LButton>
        <LButton variant="solid" :loading="busy" @click="submitChecklist">保存</LButton>
      </template>
    </LDialog>

    <LDialog v-model="tokenOpen" title="签发实施令牌" description="令牌限定本项目范围，可随时吊销。">
      <div class="form">
        <label class="form__row">
          <span>名称</span>
          <LInput v-model="tokenForm.name" placeholder="现场实施 / 客户运维" />
        </label>
        <label class="form__row">
          <span>范围</span>
          <LInput v-model="tokenForm.scopes" mono />
        </label>
        <label class="form__row">
          <span>有效天数</span>
          <LInput v-model="tokenForm.expires_in_days" type="number" />
        </label>
      </div>
      <div v-if="issued" class="issued">
        <p class="issued__warn">明文只显示这一次，关掉就看不到了。</p>
        <code class="issued__code">{{ issued.plaintext }}</code>
        <code class="issued__code">{{ issued.first_command }}</code>
        <LButton variant="outline" size="sm" @click="copy(issued.plaintext)">复制令牌</LButton>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="tokenOpen = false; issued = null">关闭</LButton>
        <LButton variant="solid" :loading="busy" @click="submitToken">签发</LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
.fde {
  padding: var(--sp-6);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-6);
  flex-wrap: wrap;
}

.back {
  border: 0;
  background: none;
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
  padding: 0;
}

.head__title {
  margin-top: var(--sp-2);
  font-family: var(--f-display);
  font-size: var(--fs-display);
}

.head__customer {
  margin-left: var(--sp-3);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.head__meta {
  display: flex;
  gap: var(--sp-4);
  flex-wrap: wrap;
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.head__actions {
  display: flex;
  gap: var(--sp-2);
}

.panel {
  border: 1px solid var(--c-line);
  background: var(--c-surface);
  padding: var(--sp-4);
}

.panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.panel__title {
  font-family: var(--f-display);
  font-size: var(--fs-sm);
  letter-spacing: 0.04em;
  margin-bottom: var(--sp-3);
}

.timeline {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  list-style: none;
}

.timeline__row {
  display: grid;
  grid-template-columns: 18px 80px 1fr 160px 110px;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid transparent;
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.timeline__row.is-current {
  border-left-color: var(--c-accent);
  background: var(--c-accent-wash);
  color: var(--c-text);
}

.timeline__label {
  color: var(--c-text);
}

.timeline__meta {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.blockers {
  margin: 0 0 var(--sp-2) var(--sp-4);
  color: var(--c-text-dim);
  font-size: var(--fs-sm);
  list-style: disc;
}

.ok-line {
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.hint {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.runview {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: var(--sp-3);
  margin-bottom: var(--sp-3);
  padding: var(--sp-3);
  border: 1px dashed var(--c-line);
}

.runview__k {
  display: block;
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.runview__blocker b {
  color: var(--c-danger);
}

.list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.list__row {
  display: flex;
  gap: var(--sp-3);
  align-items: center;
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--c-line);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.link {
  border: 0;
  background: none;
  padding: 0;
  color: var(--c-text);
  font: inherit;
  text-decoration: underline dotted;
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.form__row {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.select {
  height: var(--h-ctl);
  border: 1px solid var(--c-line);
  background: var(--c-surface-2);
  color: var(--c-text);
  padding: 0 var(--sp-2);
}

.issued {
  margin-top: var(--sp-3);
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.issued__warn {
  font-size: var(--fs-micro);
  color: var(--c-warn);
}

.issued__code {
  display: block;
  padding: var(--sp-2);
  background: var(--c-surface-2);
  border: 1px solid var(--c-line);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  word-break: break-all;
}

.error {
  color: var(--c-danger);
  font-size: var(--fs-sm);
}
</style>
