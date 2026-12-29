<script setup lang="ts">
/**
 * 检索评测：导入金标准题库、跑分并查看指标。
 *
 * 两种集分开处理，口径不能混：
 * - imported（导入的客户/自建题库，带标准答案与必中事实）→ 走 benchmark，算答案正确率；
 * - synthetic（由分块套模板生成，没有标准答案）→ 只算召回与拒答，不假装能评答案质量。
 */
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDropzone from '@design/ui/LDropzone.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LTable from '@design/ui/LTable.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { when } from '@/lib/format'
import { t } from '@/lib/t'
import { notify } from '@design/lib/toast'

interface EvalSet {
  id: string
  name: string
  question_count: number
  source: string
  created_at: string
}

interface EvalRun {
  id: string
  set_id: string
  strategy_id: string
  recall5: number
  citation_precision: number
  answer_accuracy: number
  refusal_accuracy: number
  judge_mode: string
  avg_latency_ms: number
  status: string
  created_at: string
}

interface BenchmarkResult {
  questions: number
  positives: number
  negatives: number
  recall5: number
  top1_rate?: number
  answer_accuracy: number
  strict_accuracy: number
  false_refusals: number
  refusal_accuracy: number
  avg_latency_ms: number
  judge_mode: string
  channels: string[]
  worst: { question: string; coverage?: number; missing?: string[] }[]
}

const sets = ref<EvalSet[]>([])
const runs = ref<EvalRun[]>([])
const loading = ref(false)
const running = ref('')
const errorText = ref('')
const unknownError = ref(false)
const createOpen = ref(false)
const importOpen = ref(false)
const importing = ref(false)
const form = ref({ name: '检索评测集', count: '100', negatives: '20' })
const importForm = ref({ name: '', note: '', text: '' })
const importFile = ref<File | null>(null)
const lastResult = ref<BenchmarkResult | null>(null)
const importEditor = useForm()
const createEditor = useForm()

const columns = [
  { key: 'name', title: '评测集' },
  { key: 'question_count', title: '题目', width: '72px', align: 'right' as const, mono: true },
  { key: 'source', title: '来源', width: '92px', mono: true },
  { key: 'created_at', title: '创建时间', width: '150px', mono: true },
  { key: 'actions', title: '', width: '96px', align: 'right' as const },
]

const runColumns = [
  { key: 'created_at', title: '时间', width: '150px', mono: true },
  { key: 'recall5', title: 'Recall@5', width: '96px', align: 'right' as const, mono: true },
  { key: 'answer_accuracy', title: '答案正确', width: '96px', align: 'right' as const, mono: true },
  { key: 'refusal_accuracy', title: '拒答准确', width: '96px', align: 'right' as const, mono: true },
  { key: 'judge_mode', title: '口径', width: '128px', mono: true },
  { key: 'avg_latency_ms', title: '平均时延', width: '96px', align: 'right' as const, mono: true },
]

const hasRuns = computed(() => runs.value.length > 0)
const importedCount = computed(() => sets.value.filter((row) => row.source === 'imported').length)

function pct(value: number): string {
  return `${(value * 100).toFixed(1)}%`
}

function sourceLabel(source: string): string {
  if (source === 'imported') return '导入题库'
  if (source === 'synthetic') return '合成题'
  return source
}

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [setRes, runRes] = await Promise.all([
      client.get<EvalSet[]>('/knowledge/eval'),
      client.get<EvalRun[]>('/knowledge/eval/runs'),
    ])
    sets.value = setRes.data
    runs.value = runRes.data
  } catch (err) {
    const flags = flagsFrom(err, '评测数据加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function createSet() {
  if (
    !createEditor.check(form.value, {
      name: [{ kind: 'length', max: 120 }],
      count: [{ kind: 'number', min: 100, max: 1000, integer: true, message: t('form.evalCount') }],
      negatives: [{ kind: 'number', min: 0, max: 200, integer: true }],
    })
  ) {
    return
  }
  try {
    const { data } = await client.post<EvalSet>('/knowledge/eval', {
      name: form.value.name.trim() || '检索评测集',
      count: Number(form.value.count) || 100,
      negatives: Number(form.value.negatives) || 20,
    })
    notify.ok(`已生成 ${data.question_count} 道合成题（没有标准答案，只评召回与拒答）`)
    createEditor.clear()
    createOpen.value = false
    await load()
  } catch (err) {
    if (!createEditor.accept(err)) notify.error(apiError(err, '创建评测集失败'))
  }
}

function pickFile(files: File[]) {
  importFile.value = files[0] ?? null
}

async function importSet() {
  importEditor.clear()
  const name = importForm.value.name.trim()
  if (!name) {
    importEditor.errors.name = t('form.evalName')
    return
  }
  const file =
    importFile.value ??
    (importForm.value.text.trim()
      ? new File([importForm.value.text], 'pasted.jsonl', { type: 'application/jsonl' })
      : null)
  if (!file) {
    // 文件选择器不在 LField 的控件语境里，错误落在同一个字段名上更直观
    importEditor.errors.file = t('form.evalFile')
    return
  }
  importing.value = true
  try {
    const body = new FormData()
    body.append('name', name)
    body.append('corpus_note', importForm.value.note.trim())
    body.append('file', file)
    const { data } = await client.post<{ questions: number; positives: number; negatives: number; duplicates_dropped: number }>(
      '/knowledge/eval/import-file',
      body,
      { headers: { 'content-type': 'multipart/form-data' }, timeout: 120_000 },
    )
    notify.ok(
      `已导入 ${data.questions} 题（有答案 ${data.positives} / 应拒答 ${data.negatives}` +
        (data.duplicates_dropped ? `，去重 ${data.duplicates_dropped}` : '') +
        '）',
    )
    importEditor.clear()
    importOpen.value = false
    importForm.value = { name: '', note: '', text: '' }
    importFile.value = null
    await load()
  } catch (err) {
    if (!importEditor.accept(err)) notify.error(apiError(err, '导入题库失败'))
  } finally {
    importing.value = false
  }
}

async function runSet(row: EvalSet) {
  running.value = row.id
  lastResult.value = null
  try {
    if (row.source === 'imported') {
      // 整集 100+ 题、每题一次模型调用，分钟级：给足超时，不中途放弃。
      const { data } = await client.post<BenchmarkResult>(
        `/knowledge/eval/${row.id}/benchmark`,
        { with_answer: true },
        { timeout: 20 * 60 * 1000 },
      )
      lastResult.value = data
      notify.ok(`答案正确率 ${pct(data.answer_accuracy)} · 拒答准确率 ${pct(data.refusal_accuracy)}`)
    } else {
      const { data } = await client.post<{ recall5: number; citation_precision: number; refusal_accuracy: number }>(
        `/knowledge/eval/${row.id}/run`,
        {},
        { timeout: 5 * 60 * 1000 },
      )
      notify.ok(`Recall@5 ${pct(data.recall5)} · 拒答准确率 ${pct(data.refusal_accuracy)}`)
    }
    await load()
  } catch (err) {
    notify.error(apiError(err, '运行评测失败'))
  } finally {
    running.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="EVALUATION"
        title="检索评测"
        description="导入带标准答案的题库，跑检索、作答与打分；合成题只评召回与拒答，不冒充答案质量。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="ghost" @click="createOpen = true">生成合成题</LButton>
          <LButton size="sm" variant="solid" @click="importOpen = true">导入题库</LButton>
        </template>
        <template #meta>
          <span class="meta">评测集 {{ sets.length }}</span>
          <span class="meta">导入题库 {{ importedCount }}</span>
          <span class="meta">最近运行 {{ runs.length }}</span>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="4"
        context="KnowledgeEval"
        @retry="load"
        @refresh="load"
      />
      <template v-if="!loading && !errorText && !unknownError">
        <LTable label="检索评测"
          :columns="columns"
          :rows="sets as unknown as Record<string, unknown>[]"
          empty="还没有评测集。「导入题库」需要每题带标准答案与必中事实；没有题库时可先「生成合成题」跑回归。"
        >
          <template #cell-source="{ row }">{{ sourceLabel((row as unknown as EvalSet).source) }}</template>
          <template #cell-created_at="{ row }">{{ when((row as unknown as EvalSet).created_at) }}</template>
          <template #cell-actions="{ row }">
            <LButton
              size="sm"
              variant="plain"
              :loading="running === (row as unknown as EvalSet).id"
              @click="runSet(row as unknown as EvalSet)"
            >
              跑分
            </LButton>
          </template>
        </LTable>

        <section v-if="running" class="hint">
          正在跑分：每题一次检索加一次模型作答，100 题约 2–4 分钟，请勿关闭页面。
        </section>

        <section v-if="lastResult" class="result">
          <h2 class="result__title">本次结果</h2>
          <div class="result__grid">
            <div class="metric">
              <span class="metric__label">Recall@5</span>
              <b class="metric__value">{{ pct(lastResult.recall5) }}</b>
            </div>
            <div v-if="lastResult.top1_rate !== undefined" class="metric">
              <span class="metric__label">参考文档排第一</span>
              <b class="metric__value">{{ pct(lastResult.top1_rate) }}</b>
            </div>
            <div class="metric">
              <span class="metric__label">答案正确率</span>
              <b class="metric__value">{{ pct(lastResult.answer_accuracy) }}</b>
            </div>
            <div class="metric">
              <span class="metric__label">严格通过率</span>
              <b class="metric__value">{{ pct(lastResult.strict_accuracy) }}</b>
            </div>
            <div class="metric">
              <span class="metric__label">拒答准确率</span>
              <b class="metric__value">{{ pct(lastResult.refusal_accuracy) }}</b>
            </div>
            <div class="metric">
              <span class="metric__label">让答却拒答</span>
              <b class="metric__value">{{ lastResult.false_refusals }} 题</b>
            </div>
            <div class="metric">
              <span class="metric__label">平均时延</span>
              <b class="metric__value">{{ lastResult.avg_latency_ms }} ms</b>
            </div>
          </div>
          <p class="result__note">
            共 {{ lastResult.questions }} 题（有答案 {{ lastResult.positives }} / 应拒答 {{ lastResult.negatives }}），
            通道 {{ lastResult.channels.join('、') || '—' }}，口径 {{ lastResult.judge_mode }}。
            答案正确率按「必中事实」覆盖率计，换说法不影响，漏掉关键数字会扣分。
          </p>
          <div v-if="lastResult.worst.length" class="worst">
            <h3 class="worst__title">覆盖最低的题</h3>
            <ul class="worst__list">
              <li v-for="item in lastResult.worst" :key="item.question">
                <span class="worst__score">{{ item.coverage !== undefined ? pct(item.coverage) : '—' }}</span>
                <span class="worst__question">{{ item.question }}</span>
                <span class="worst__missing">缺：{{ (item.missing || []).join('、') || '—' }}</span>
              </li>
            </ul>
          </div>
        </section>

        <section class="runs">
          <h2 class="runs__title">最近运行</h2>
          <LTable label="最近运行"
            v-if="hasRuns"
            :columns="runColumns"
            :rows="runs as unknown as Record<string, unknown>[]"
            empty="还没有运行记录。"
          >
            <template #cell-created_at="{ row }">{{ when((row as unknown as EvalRun).created_at) }}</template>
            <template #cell-recall5="{ row }">{{ pct((row as unknown as EvalRun).recall5) }}</template>
            <template #cell-answer_accuracy="{ row }">
              {{ pct((row as unknown as EvalRun).answer_accuracy) }}
            </template>
            <template #cell-refusal_accuracy="{ row }">
              {{ pct((row as unknown as EvalRun).refusal_accuracy) }}
            </template>
            <template #cell-judge_mode="{ row }">{{ (row as unknown as EvalRun).judge_mode }}</template>
            <template #cell-avg_latency_ms="{ row }">
              {{ (row as unknown as EvalRun).avg_latency_ms }} ms
            </template>
          </LTable>
          <LEmpty v-else compact title="还没有运行记录" hint="选一个评测集点「跑分」，结果会落库并可随时回看。" />
        </section>
      </template>

      <LDialog
        v-model="importOpen"
        title="导入题库"
        description="JSON 数组、JSONL 或 CSV（表头 question,answer,facts,document,kind）。参考文档必须是已入库文档。"
        :width="620"
      >
        <div class="stack">
          <LField label="名称" name="name" :error="importEditor.errors.name" required>
            <LInput v-model="importForm.name" placeholder="客户制度问答 120 问" />
          </LField>
          <LField label="语料说明" hint="写清题目出自哪批文档、谁标注，指标才有可比性">
            <LInput v-model="importForm.note" placeholder="2026Q4 制度汇编 10 篇，业务专家标注" />
          </LField>
          <LField label="题库文件" name="file" :error="importEditor.errors.file">
            <LDropzone
              accept=".jsonl,.json,.csv,.txt"
              :hint="importFile ? importFile.name : '拖入或点击选择；也可直接粘贴到下方'"
              @files="pickFile"
            />
          </LField>
          <LField label="或粘贴 JSONL" hint="每行一个 JSON 对象；与文件二选一">
            <LTextarea v-model="importForm.text" :rows="6" mono placeholder='{"question":"账期多少天？","answer":"45 个自然日","facts":["45 个自然日"],"document":"资金支付与账期管理办法"}' />
          </LField>
        </div>
        <template #footer>
          <LButton variant="ghost" @click="importOpen = false">取消</LButton>
          <LButton variant="solid" :loading="importing" @click="importSet">导入</LButton>
        </template>
      </LDialog>

      <LDialog v-model="createOpen" title="生成合成题" description="从已入库文档的分块套模板生成问题，没有标准答案，只能评召回与拒答。">
        <div class="stack">
          <LField label="名称" name="name" :error="createEditor.errors.name">
            <LInput v-model="form.name" placeholder="检索评测集" />
          </LField>
          <LField
            label="正例题数"
            name="count"
            :error="createEditor.errors.count"
            hint="同一分块会按多种问法轮转，保证题量达标"
          >
            <LInput v-model="form.count" mono />
          </LField>
          <LField label="语料外题数" name="negatives" :error="createEditor.errors.negatives" hint="用于计算拒答准确率">
            <LInput v-model="form.negatives" mono />
          </LField>
        </div>
        <template #footer>
          <LButton variant="ghost" @click="createOpen = false">取消</LButton>
          <LButton variant="solid" @click="createSet">生成</LButton>
        </template>
      </LDialog>
    </div>
  </div>
</template>

<style scoped>
.alert {
  padding: var(--sp-3) var(--sp-4);
  margin-bottom: var(--sp-4);
  border-left: 2px solid var(--c-danger);
  background: var(--c-danger-wash);
  color: var(--c-danger);
  font-size: var(--fs-meta);
}

.hint {
  margin-top: var(--sp-4);
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid var(--c-warn);
  background: var(--c-warn-wash);
  color: var(--c-text-dim);
  font-size: var(--fs-meta);
}

.result {
  margin-top: var(--sp-5);
  padding-top: var(--sp-4);
  border-top: 1px solid var(--c-line);
}

.result__title,
.runs__title,
.worst__title {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--c-text-dim);
}

.result__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: var(--sp-3);
}

.metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--sp-3);
  border: 1px solid var(--c-line);
  background: var(--c-surface-2);
}

.metric__label {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.metric__value {
  font-family: var(--f-mono);
  font-size: var(--fs-lead);
  font-variant-numeric: tabular-nums;
  color: var(--c-text);
}

.result__note {
  margin: var(--sp-3) 0 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.worst {
  margin-top: var(--sp-4);
}

.worst__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.worst__score {
  display: inline-block;
  width: 56px;
  font-family: var(--f-mono);
  color: var(--c-warn);
}

.worst__question {
  margin-right: var(--sp-2);
}

.worst__missing {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.runs {
  margin-top: var(--sp-6);
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
</style>
