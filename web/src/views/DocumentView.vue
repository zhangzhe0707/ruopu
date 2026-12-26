<script setup lang="ts">
/**
 * 文档工作台：把 `/blocks`、`/tables`、`/metadata`、`/versions`、`/quality`、
 * `/lifecycle`、`/import-jobs`、`/failures` 八类已有数据接上界面。
 *
 * 背景：后端 24 条文档域接口里，前端此前只用了 4 条（列表/上传/删除/检索），
 * 解析做到块级与表格级，但用户点进去只能看到一段截断文本。这个页面是这些能力
 * 唯一的出口，本身不新增任何接口。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import DocBlocks, { type DocBlockRow } from '@/components/DocBlocks.vue'
import DocTable, { type DocTableRow } from '@/components/DocTable.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LProgress from '@design/ui/LProgress.vue'
import LTabs from '@design/ui/LTabs.vue'
import LTag from '@design/ui/LTag.vue'
import { client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { matchBlock, scrollToBlock } from '@/lib/deepLink'
import { bytes, when } from '@/lib/format'
import { notify } from '@design'
import { useSession } from '@/stores/session'

interface DocumentInfo {
  id: string
  title: string
  source_type: string
  filename: string
  size_bytes: number
  status: string
  chunk_count: number
  visibility: string
  embedding_channel: string
  created_at: string
}

interface MetadataInfo {
  title?: string
  author?: string
  created_date?: string
  modified_date?: string
  page_count?: number
  section_count?: number
  classification?: string
  extra?: { kind?: string; heuristic_tables?: number }
}

interface VersionRow {
  version: number
  title: string
  sha256: string
  chunk_count: number
  note: string
  is_active: boolean
  created_at: string
}

interface QualityInfo {
  completeness: number
  garbled_ratio: number
  table_fidelity: number
  ocr_confidence: number
  score: number
  corrected_by: string | null
  note: string
  weights: string
}

interface LifecycleInfo {
  current: string
  allowed: string[]
  history: { from: string; to: string; reason: string; at: string }[]
}

interface ImportJob {
  id: string
  status: string
  total: number
  processed: number
  succeeded: number
  failed: number
  progress: number
  items?: { filename: string; status: string; error?: string }[]
}

interface FailureRow {
  id: string
  document_id: string
  filename: string
  stage: string
  error: string
  attempts: number
  status: string
}

const STATE_LABEL: Record<string, string> = {
  draft: '草稿',
  pending_review: '待审',
  published: '已发布',
  expired: '已失效',
  offline: '已下线',
  archived: '已归档',
}

const route = useRoute()
const router = useRouter()
const session = useSession()

const documentId = computed(() => String(route.params.id || ''))
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const tab = ref('blocks')

const doc = ref<DocumentInfo | null>(null)
const blocks = ref<DocBlockRow[]>([])
const tables = ref<DocTableRow[]>([])
const metadata = ref<MetadataInfo | null>(null)
const versions = ref<VersionRow[]>([])
const quality = ref<QualityInfo | null>(null)
const lifecycle = ref<LifecycleInfo | null>(null)
const jobs = ref<ImportJob[]>([])
const failures = ref<FailureRow[]>([])
const highlight = ref<number | null>(null)
const locateNote = ref('')

const tabs = computed(() => [
  { key: 'blocks', label: '正文', hint: String(blocks.value.length) },
  { key: 'tables', label: '表格', hint: String(tables.value.length) },
  { key: 'meta', label: '元数据与质量' },
  { key: 'versions', label: '版本与流转', hint: String(versions.value.length) },
  { key: 'ops', label: '导入与失败', hint: String(failures.value.length) },
])

const docFailures = computed(() => failures.value.filter((row) => row.document_id === documentId.value))

const versionDialog = ref(false)
const versionNote = ref('')
const qualityDialog = ref(false)
const qualityScore = ref('')
const qualityNote = ref('')
const busy = ref(false)

async function load() {
  if (!documentId.value) return
  loading.value = true
  errorText.value = ''
  unknownError.value = false
  try {
    const id = documentId.value
    const [docRes, blocksRes, tablesRes, versionsRes, qualityRes, lifecycleRes, jobsRes, failuresRes] =
      await Promise.all([
        client.get<DocumentInfo>(`/knowledge/documents/${id}`),
        client.get<DocBlockRow[]>(`/knowledge/documents/${id}/blocks`),
        client.get<DocTableRow[]>(`/knowledge/documents/${id}/tables`),
        client.get<VersionRow[]>(`/knowledge/documents/${id}/versions`),
        client.get<QualityInfo>(`/knowledge/documents/${id}/quality`),
        client.get<LifecycleInfo>(`/knowledge/documents/${id}/lifecycle`),
        client.get<ImportJob[]>('/knowledge/import-jobs'),
        client.get<FailureRow[]>('/knowledge/failures'),
      ])
    doc.value = docRes.data
    blocks.value = Array.isArray(blocksRes.data) ? blocksRes.data : []
    tables.value = Array.isArray(tablesRes.data) ? tablesRes.data : []
    versions.value = Array.isArray(versionsRes.data) ? versionsRes.data : []
    quality.value = qualityRes.data
    qualityScore.value = qualityRes.data?.score != null ? qualityRes.data.score.toFixed(2) : ''
    lifecycle.value = lifecycleRes.data
    jobs.value = Array.isArray(jobsRes.data) ? jobsRes.data : []
    failures.value = Array.isArray(failuresRes.data) ? failuresRes.data : []
    // 元数据可能尚未生成：404 是正常状态，显示「解析后可见」而不是报错。
    metadata.value = await client
      .get<MetadataInfo>(`/knowledge/documents/${id}/metadata`)
      .then((res) => res.data)
      .catch((err) => {
        if ((err as { response?: { status?: number } }).response?.status === 404) return null
        throw err
      })
    await locateFromQuery()
  } catch (error) {
    const flags = flagsFrom(error, '没能读取文档详情')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

/** 深链定位：`?chunk=` 走 `/locate`，用页码 + 段落找块，找不到就退回顶部。 */
async function locateFromQuery() {
  const chunkId = typeof route.query.chunk === 'string' ? route.query.chunk : ''
  const pageParam = Number(route.query.page)
  const paragraphParam = Number(route.query.paragraph)
  let targetPage = Number.isFinite(pageParam) && pageParam > 0 ? pageParam : null
  let targetParagraph = Number.isFinite(paragraphParam) ? paragraphParam : null
  if (chunkId) {
    try {
      const { data } = await client.get<{
        chunk: { page: number | null; paragraph: number | null; ordinal: number }
      }>(`/knowledge/documents/${documentId.value}/locate`, { params: { chunk_id: chunkId } })
      targetPage = data.chunk.page ?? targetPage
      targetParagraph = data.chunk.paragraph ?? targetParagraph
    } catch {
      locateNote.value = '定位失败，已显示文档开头'
    }
  }
  const ordinal = matchBlock(blocks.value, { page: targetPage, paragraph: targetParagraph })
  if (ordinal == null) return
  highlight.value = ordinal
  tab.value = 'blocks'
  window.setTimeout(() => {
    if (!scrollToBlock(ordinal)) {
      locateNote.value = '原文已变更，定位到最近位置'
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  }, 120)
  window.setTimeout(() => {
    if (highlight.value === ordinal) highlight.value = null
  }, 2400)
}

async function createVersion() {
  busy.value = true
  try {
    await client.post(`/knowledge/documents/${documentId.value}/versions`, { note: versionNote.value || '手动建版' })
    notify.ok('已生成新版本')
    versionDialog.value = false
    versionNote.value = ''
    await load()
  } catch (error) {
    notify.error(flagsFrom(error, '建版失败').error)
  } finally {
    busy.value = false
  }
}

async function activateVersion(version: number) {
  if (!window.confirm(`激活第 ${version} 版会用该版快照重建全部分块与向量，检索结果随之变化。继续？`)) return
  busy.value = true
  try {
    await client.post(`/knowledge/documents/${documentId.value}/versions/${version}/activate`)
    notify.ok(`已激活第 ${version} 版`)
    await load()
  } catch (error) {
    notify.error(flagsFrom(error, '激活失败').error)
  } finally {
    busy.value = false
  }
}

async function correctQuality() {
  const parsed = Number(qualityScore.value)
  if (!Number.isFinite(parsed) || parsed < 0 || parsed > 1) {
    notify.error('质量分需在 0 到 1 之间')
    return
  }
  busy.value = true
  try {
    const { data } = await client.patch<QualityInfo>(`/knowledge/documents/${documentId.value}/quality`, {
      score: parsed,
      note: qualityNote.value || '人工校正',
    })
    quality.value = data
    qualityDialog.value = false
    notify.ok('质量分已人工校正（后续自动算法不再覆盖）')
  } catch (error) {
    notify.error(flagsFrom(error, '校正失败').error)
  } finally {
    busy.value = false
  }
}

async function transition(next: string) {
  busy.value = true
  try {
    await client.post(`/knowledge/documents/${documentId.value}/lifecycle`, { status: next, reason: '界面流转' })
    notify.ok(`已流转到${STATE_LABEL[next] ?? next}`)
    await load()
  } catch (error) {
    notify.error(flagsFrom(error, '流转失败').error)
  } finally {
    busy.value = false
  }
}

function jumpToBlock(ordinal: number) {
  tab.value = 'blocks'
  window.setTimeout(() => scrollToBlock(ordinal), 60)
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="DOCUMENT"
        :title="doc?.title || '文档详情'"
        :description="doc ? `${doc.filename} · ${doc.chunk_count} 块 · ${bytes(doc.size_bytes)}` : '正在读取文档'"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="router.push('/knowledge')">返回知识库</LButton>
          <LTag v-if="doc" :tone="doc.embedding_channel === 'semantic' ? 'ok' : 'warn'" dense>
            {{ doc.embedding_channel === 'semantic' ? '语义检索' : '关键词检索' }}
          </LTag>
          <LTag v-if="lifecycle" dense>{{ STATE_LABEL[lifecycle.current] || lifecycle.current }}</LTag>
        </template>
      </PageHeader>

      <p v-if="locateNote" class="notice" role="status">{{ locateNote }}</p>

      <LAsyncState
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="8"
        context="文档详情"
        @retry="load"
        @refresh="load"
      >
        <LTabs v-model="tab" :items="tabs">
          <template #blocks>
            <div class="pane">
              <div class="pane__head">
                <LEtchLabel text="BLOCKS" />
                <span class="pane__hint">标题层级、段落、列表、图注与表格占位按原文顺序还原；点「表格」页看网格。</span>
              </div>
              <DocBlocks :blocks="blocks" :highlight="highlight" />
            </div>
          </template>

          <template #tables>
            <div class="pane">
              <div class="pane__head">
                <LEtchLabel text="TABLES" />
                <span class="pane__hint">合并单元格已还原为 rowspan/colspan；标「启发式还原」的表格来自版式推断。</span>
              </div>
              <DocTable v-for="table in tables" :key="table.ordinal" :table="table" class="table-gap" />
              <p v-if="tables.length === 0" class="pane__empty">这份文档没有解析出表格。</p>
            </div>
          </template>

          <template #meta>
            <div class="pane grid2">
              <section class="card">
                <header class="card__head"><LEtchLabel text="METADATA" /></header>
                <dl v-if="metadata" class="kv">
                  <div><dt>标题</dt><dd>{{ metadata.title || '—' }}</dd></div>
                  <div><dt>作者</dt><dd>{{ metadata.author || '—' }}</dd></div>
                  <div><dt>原文日期</dt><dd>{{ metadata.created_date || '—' }}</dd></div>
                  <div><dt>页数</dt><dd>{{ metadata.page_count ?? '—' }}</dd></div>
                  <div><dt>章节数</dt><dd>{{ metadata.section_count ?? '—' }}</dd></div>
                  <div><dt>密级</dt><dd>{{ metadata.classification || '—' }}</dd></div>
                  <div><dt>启发式表格</dt><dd>{{ metadata.extra?.heuristic_tables ?? 0 }}</dd></div>
                </dl>
                <p v-else class="pane__empty">元数据尚未生成 —— 解析完成后可见。</p>
              </section>

              <section class="card">
                <header class="card__head">
                  <LEtchLabel text="QUALITY" />
                  <LButton v-if="session.isAdmin" size="sm" variant="plain" @click="qualityDialog = true">人工校正</LButton>
                </header>
                <template v-if="quality">
                  <div class="score">
                    <span class="score__num">{{ Math.round(quality.score * 100) }}</span>
                    <span class="score__unit">/100</span>
                    <span v-if="quality.corrected_by" class="score__lock">
                      <LLamp state="ok" /> 已人工校正（{{ quality.corrected_by }}）
                    </span>
                  </div>
                  <div class="bars">
                    <div class="bars__row"><span>完整度</span><LProgress :value="quality.completeness" :max="1" show-value /></div>
                    <div class="bars__row"><span>表格还原</span><LProgress :value="quality.table_fidelity" :max="1" show-value tone="ok" /></div>
                    <div class="bars__row"><span>乱码率（越低越好）</span><LProgress :value="quality.garbled_ratio" :max="1" show-value tone="danger" /></div>
                    <div class="bars__row"><span>OCR 置信度</span><LProgress :value="quality.ocr_confidence" :max="1" show-value tone="warn" /></div>
                  </div>
                  <p class="pane__hint">{{ quality.weights }}</p>
                  <p v-if="quality.note" class="pane__hint">备注：{{ quality.note }}</p>
                </template>
                <p v-else class="pane__empty">还没有质量评分。</p>
              </section>
            </div>
          </template>

          <template #versions>
            <div class="pane grid2">
              <section class="card">
                <header class="card__head">
                  <LEtchLabel text="VERSIONS" />
                  <LButton v-if="session.isAdmin" size="sm" variant="plain" @click="versionDialog = true">新建版本</LButton>
                </header>
                <ul class="vers">
                  <li v-for="row in versions" :key="row.version" class="vers__row">
                    <span class="vers__no">v{{ row.version }}</span>
                    <span class="vers__main">
                      <b>{{ row.title }}</b>
                      <span class="vers__sub">{{ row.chunk_count }} 块 · {{ when(row.created_at) }} · {{ row.note }}</span>
                    </span>
                    <LTag v-if="row.is_active" tone="ok" dense>生效中</LTag>
                    <LButton
                      v-else-if="session.isAdmin"
                      size="sm"
                      variant="outline"
                      :loading="busy"
                      @click="activateVersion(row.version)"
                    >
                      激活
                    </LButton>
                  </li>
                </ul>
                <p v-if="versions.length === 0" class="pane__empty">还没有版本记录。</p>
              </section>

              <section class="card">
                <header class="card__head"><LEtchLabel text="LIFECYCLE" /></header>
                <template v-if="lifecycle">
                  <p class="life__now">当前状态：<b>{{ STATE_LABEL[lifecycle.current] || lifecycle.current }}</b></p>
                  <div class="life__acts">
                    <LButton
                      v-for="next in lifecycle.allowed"
                      :key="next"
                      size="sm"
                      variant="outline"
                      :disabled="!session.isAdmin || busy"
                      @click="transition(next)"
                    >
                      转到{{ STATE_LABEL[next] || next }}
                    </LButton>
                    <span v-if="lifecycle.allowed.length === 0" class="pane__hint">已是终态，不能继续流转。</span>
                  </div>
                  <ol class="life__history">
                    <li v-for="(item, index) in lifecycle.history" :key="index">
                      {{ STATE_LABEL[item.from] || item.from }} → {{ STATE_LABEL[item.to] || item.to }}
                      <span class="pane__hint">（{{ item.reason || '无备注' }} · {{ when(item.at) }}）</span>
                    </li>
                  </ol>
                </template>
              </section>
            </div>
          </template>

          <template #ops>
            <div class="pane grid2">
              <section class="card">
                <header class="card__head"><LEtchLabel text="IMPORT JOBS" /></header>
                <ul class="jobs">
                  <li v-for="job in jobs.slice(0, 5)" :key="job.id" class="jobs__row">
                    <span class="jobs__id is-mono">{{ job.id.slice(-6) }}</span>
                    <span class="jobs__state">{{ job.status }}</span>
                    <span class="jobs__count">{{ job.succeeded }}/{{ job.total }} 成功 · {{ job.failed }} 失败</span>
                    <LProgress :value="job.progress" :max="100" />
                  </li>
                </ul>
                <p v-if="jobs.length === 0" class="pane__empty">没有批量导入记录。</p>
                <p class="pane__hint">批量导入是同步执行：接口返回时任务已结束，进度只可能是 0 或 100。</p>
              </section>

              <section class="card">
                <header class="card__head"><LEtchLabel text="FAILURES" /></header>
                <ul class="fails">
                  <li v-for="row in docFailures" :key="row.id" class="fails__row">
                    <span class="fails__stage">{{ row.stage }}</span>
                    <span class="fails__err">{{ row.error }}</span>
                    <span class="fails__meta">第 {{ row.attempts }} 次 · {{ row.status }}</span>
                  </li>
                </ul>
                <p v-if="docFailures.length === 0" class="pane__empty">这份文档没有失败记录。</p>
              </section>
            </div>
          </template>
        </LTabs>

        <p v-if="tables.length" class="foot">
          表格块：
          <button
            v-for="table in tables"
            :key="table.ordinal"
            type="button"
            class="foot__link"
            @click="jumpToBlock(blocks.find((b) => b.kind === 'table')?.ordinal ?? blocks[0]?.ordinal ?? 0)"
          >
            #{{ table.ordinal }}
          </button>
        </p>
      </LAsyncState>
    </div>

    <LDialog v-model="versionDialog" title="新建版本" description="把当前解析结果固化成一个可回滚的快照。">
      <LField label="备注" hint="例如「人工修正表格后」">
        <LInput v-model="versionNote" placeholder="手动建版" />
      </LField>
      <template #footer>
        <LButton variant="ghost" @click="versionDialog = false">取消</LButton>
        <LButton variant="solid" :loading="busy" @click="createVersion">创建</LButton>
      </template>
    </LDialog>

    <LDialog v-model="qualityDialog" title="人工校正质量分" description="校正后自动算法不再覆盖该文档的评分。">
      <div class="form">
        <LField label="质量分" hint="0 到 1 之间，例如 0.85">
          <LInput v-model="qualityScore" placeholder="0.85" />
        </LField>
        <LField label="备注">
          <LInput v-model="qualityNote" placeholder="人工复核" />
        </LField>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="qualityDialog = false">取消</LButton>
        <LButton variant="solid" :loading="busy" @click="correctQuality">保存</LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
.pane {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.grid2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: var(--sp-4);
  align-items: start;
}

.pane__head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-4);
}

.pane__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.pane__empty {
  padding: var(--sp-5);
  border: 1px dashed var(--c-line);
  border-radius: var(--r-1);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.notice {
  padding: var(--sp-3) var(--sp-4);
  border-left: 2px solid var(--c-warn);
  background: var(--c-warn-wash);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-5);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.kv {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.kv div {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-4);
  font-size: var(--fs-meta);
}

.kv dt {
  color: var(--c-text-mute);
}

.kv dd {
  color: var(--c-text-dim);
  text-align: right;
}

.score {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
}

.score__num {
  font-family: var(--f-display);
  font-size: 34px;
  font-weight: 700;
  letter-spacing: var(--ls-tight);
}

.score__unit {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.score__lock {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  margin-left: auto;
  font-size: var(--fs-micro);
  color: var(--c-ok);
}

.bars {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.bars__row {
  display: grid;
  grid-template-columns: 140px 1fr;
  align-items: center;
  gap: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.vers,
.jobs,
.fails,
.life__history {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.vers__row,
.jobs__row {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  padding: var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  font-size: var(--fs-meta);
}

.vers__no {
  font-family: var(--f-mono);
  color: var(--c-accent);
}

.vers__main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1 1 auto;
  min-width: 0;
}

.vers__sub,
.jobs__count,
.fails__meta {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.jobs__row {
  display: grid;
  grid-template-columns: 64px 80px 1fr;
  gap: var(--sp-3);
}

.jobs__row :deep(.lprog) {
  grid-column: 1 / -1;
}

.fails__row {
  display: grid;
  grid-template-columns: 64px 1fr;
  gap: var(--sp-2) var(--sp-3);
  padding: var(--sp-3);
  border-left: 2px solid var(--c-danger);
  background: var(--c-danger-wash);
  font-size: var(--fs-meta);
}

.fails__stage {
  font-family: var(--f-mono);
  color: var(--c-danger);
}

.fails__meta {
  grid-column: 1 / -1;
}

.life__now {
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.life__acts {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
}

.life__history li {
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.foot {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-4);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.foot__link {
  padding: 1px 6px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  font-family: var(--f-mono);
  color: var(--c-accent);
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.table-gap {
  margin-bottom: var(--sp-4);
}
</style>
