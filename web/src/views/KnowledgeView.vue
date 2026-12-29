<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { t } from '@/lib/t'
import { useRoute, useRouter } from 'vue-router'
import { parseDeepLink } from '@/lib/deepLink'
import PageHeader from '@/components/PageHeader.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LDrawer from '@design/ui/LDrawer.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LDropzone from '@design/ui/LDropzone.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LSearchInput from '@design/ui/LSearchInput.vue'
import LInput from '@design/ui/LInput.vue'
import LSelect from '@design/ui/LSelect.vue'
import LSwitch from '@design/ui/LSwitch.vue'
import LTable from '@design/ui/LTable.vue'
import LTabs from '@design/ui/LTabs.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import LTextarea from '@design/ui/LTextarea.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { bytes, when } from '@/lib/format'
import { channelLabel, statusLabel } from '@/lib/labels'
import { notify } from '@design/lib/toast'

interface DocumentRow {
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
  error?: string
  needs_index?: boolean
  indexed_chunks?: number
  index_progress?: number
}

interface SearchHit {
  title: string
  citation: string
  snippet: string
  document_id: string
  score: number
  chunk_id?: string
  deep_link?: string
  final_score?: number
  matched_by?: string
  rank?: number
}

interface SearchDecision {
  outcome: string
  reason: string
  top_score: number
  threshold: number
  message: string
  verification_required?: boolean
}

interface SearchFusion {
  keyword_candidates: number
  vector_candidates: number
  keyword_weight: number
  vector_weight: number
  rerank: string
  vector_note: string
}

interface SearchResult {
  channel: string
  reason?: string
  query: string
  hits: SearchHit[]
  decision?: SearchDecision
  fusion?: SearchFusion
  acl_denied?: string[]
}

interface GraphNode {
  id: string
  name: string
  type: string
}

interface GraphEdge {
  from: string
  to: string
  relation: string
  weight: number
}

const route = useRoute()
const router = useRouter()

const tab = ref('documents')
const documents = ref<DocumentRow[]>([])
const loading = ref(false)
const uploading = ref(false)
const errorText = ref('')
const unknownError = ref(false)
/** 检索是动作而不是列表状态：它的失败留在结果区，不占用页面的四态 */
const searchError = ref('')
const textEditor = useForm()

const uploadOpen = ref(false)
const textOpen = ref(false)
/** 扫描件与图片型 PDF 没有文本层：默认拒绝，只有显式开启才先入库再 OCR。 */
const ocrFallback = ref(false)
const detailOpen = ref(false)
const detail = ref<DocumentRow | null>(null)
const retryingIndex = ref(false)

const searchQuery = ref('')
// LSearchInput 的去抖会让 searchQuery 落后于输入框；按钮点击先 flush 取值。
const searchInput = ref<{ flush: () => string } | null>(null)
const searchTopK = ref('5')
const searching = ref(false)
const searchResult = ref<SearchResult | null>(null)
const located = ref<{ title: string; text: string; deep_link: string } | null>(null)
const locating = ref('')
const graph = ref<{ nodes: GraphNode[]; edges: GraphEdge[] } | null>(null)
const graphLoading = ref(false)

const textForm = reactive({ title: '', content: '', source_type: 'md' })

const ACCEPT = '.md,.markdown,.txt,.pdf,.docx,.xlsx,.pptx'

const columns = [
  { key: 'title', title: '文档' },
  { key: 'source_type', title: '类型', width: '90px' },
  { key: 'chunk_count', title: '分块', width: '64px', align: 'right' as const, mono: true },
  { key: 'embedding_channel', title: '检索模型来源', width: '132px' },
  { key: 'size_bytes', title: '大小', width: '84px', align: 'right' as const, mono: true },
  { key: 'created_at', title: '入库时间', width: '150px', mono: true },
  { key: 'actions', title: '', width: '120px', align: 'right' as const },
]

/** 文档类型按人话显示；未知类型原样透出，不硬编一个错标签。 */
const TYPE_LABEL: Record<string, string> = {
  md: 'Markdown',
  markdown: 'Markdown',
  txt: '纯文本',
  pdf: 'PDF',
  docx: 'Word',
  xlsx: 'Excel',
  pptx: 'PPT',
  html: '网页',
  htm: '网页',
}

function typeLabel(value: string): string {
  return TYPE_LABEL[String(value || '').toLowerCase()] || value || '—'
}

const topKOptions = [
  { label: '3 段', value: '3' },
  { label: '5 段', value: '5' },
  { label: '8 段', value: '8' },
]

const sourceOptions = [
  { label: 'Markdown', value: 'md' },
  { label: '纯文本', value: 'txt' },
]

const retrievalLabel = computed(() => {
  const channel = searchResult.value?.channel
  if (channel === 'semantic') return '语义检索'
  if (channel === 'keyword') return '关键词检索'
  return channel || '—'
})

const retrievalTone = computed(() => (searchResult.value?.channel === 'semantic' ? 'ok' : 'warn'))

/** 语料模型来源：按已入库文档的 embedding_channel 汇总，未配置嵌入模型时明确标注为关键词。 */
const corpusChannel = computed(() => {
  if (!documents.value.length) return { label: '尚未入库', state: 'off' as const }
  const semantic = documents.value.filter((item) => item.embedding_channel === 'semantic').length
  if (semantic === documents.value.length) return { label: '语义检索', state: 'ok' as const }
  if (semantic > 0) return { label: `混合（${semantic}/${documents.value.length} 语义）`, state: 'warn' as const }
  return { label: '关键词检索', state: 'warn' as const }
})

async function loadDocuments() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<DocumentRow[]>('/knowledge/documents')
    documents.value = data
  } catch (err) {
    const flags = flagsFrom(err, '文档列表加载失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function uploadFiles(files: File[]) {
  if (files.length === 0) return
  uploading.value = true
  const succeeded: string[] = []
  const pending: string[] = []
  const failed: string[] = []
  for (const file of files) {
    const form = new FormData()
    form.append('file', file)
    form.append('visibility', 'tenant')
    if (ocrFallback.value) form.append('ocr_fallback', 'true')
    try {
      await client.post('/knowledge/documents', form, {
        headers: { 'content-type': 'multipart/form-data' },
        // 8MB 文本要切 5000+ 块，嵌入按上游上限 10 条一批，实测一两分钟。
        // 超时设短了会出现「界面报失败、文档其实已入库」，用户重传又得一份重复文档。
        timeout: 300000,
      }).then((resp) => {
        // 大文档走后台索引：这里必须如实告诉用户「还没好」，否则他会立刻检索然后以为坏了
        if (resp.data?.status === 'indexing') pending.push(file.name)
        else succeeded.push(file.name)
      })
    } catch (err) {
      failed.push(`${file.name}：${apiError(err, '上传失败')}`)
    }
  }
  uploading.value = false
  await loadDocuments()
  if (succeeded.length) notify.ok(`已入库 ${succeeded.length} 个文件`)
  if (pending.length) notify.ok(`${pending.length} 个文件较大，已提交后台建立索引，完成前只能按关键词检索`)
  if (failed.length) notify.error(failed[0])
  if (!failed.length) uploadOpen.value = false
}

async function addText() {
  if (
    !textEditor.check(textForm, {
      title: [{ kind: 'length', max: 200 }],
      content: [{ kind: 'required', label: '内容' }],
    })
  ) {
    return
  }
  try {
    await client.post('/knowledge/text', {
      // 后端在标题为空时会退化成文件名（document.md），这里补一个可读的默认名
      title: textForm.title.trim() || '未命名文档',
      content: textForm.content,
      source_type: textForm.source_type,
      visibility: 'tenant',
    })
    notify.ok('已入库')
    textEditor.clear()
    textOpen.value = false
    textForm.title = ''
    textForm.content = ''
    await loadDocuments()
  } catch (err) {
    if (!textEditor.accept(err)) notify.error(apiError(err, '入库失败'))
  }
}

async function remove(row: DocumentRow) {
  try {
    await client.delete(`/knowledge/documents/${row.id}`)
    notify.ok(`已删除《${row.title}》`)
    await loadDocuments()
  } catch (err) {
    notify.error(apiError(err, '删除失败'))
  }
}

// 只补缺的向量：大文档算到一半失败时，删掉重传等于把几千块白算的扔掉
async function retryIndex(row: DocumentRow) {
  retryingIndex.value = true
  try {
    await client.post(`/knowledge/documents/${row.id}/index`)
    notify.ok(t('knowledge.retryQueued'))
    detail.value = { ...row, status: 'indexing' }
    await loadDocuments()
  } catch (err) {
    notify.error(apiError(err, t('knowledge.retryFailed')))
  } finally {
    retryingIndex.value = false
  }
}

async function search() {
  // 先 flush：按钮点击时输入可能还停在 300ms 去抖窗口里，
  // searchQuery 尚未更新，直接读它会得到空串并静默 return（DEF-09）。
  const query = (searchInput.value?.flush() ?? searchQuery.value).trim()
  if (!query) return
  searching.value = true
  errorText.value = ''
  located.value = null
  try {
    const { data } = await client.post<SearchResult>('/knowledge/search', {
      query,
      top_k: Number(searchTopK.value),
    })
    searchResult.value = data
    searchError.value = ''
  } catch (err) {
    searchError.value = apiError(err, '检索失败')
  } finally {
    searching.value = false
  }
}

/** 定位原文：拿分块的首尾页码与段落区间，并给出可跳转的 deep link。 */
async function locateHit(hit: SearchHit) {
  locating.value = hit.chunk_id || hit.document_id
  try {
    const { data } = await client.get<{
      document: { title: string }
      chunk: { text: string }
      deep_link: string
    }>(`/knowledge/documents/${hit.document_id}/locate`, {
      params: { chunk_id: hit.chunk_id || '' },
    })
    located.value = { title: data.document.title, text: data.chunk.text, deep_link: data.deep_link }
  } catch (err) {
    notify.error(apiError(err, '定位原文失败'))
  } finally {
    locating.value = ''
  }
}

async function loadGraph() {
  graphLoading.value = true
  try {
    const { data } = await client.get<{ nodes: GraphNode[]; edges: GraphEdge[] }>('/knowledge/graph')
    graph.value = data
  } catch (err) {
    notify.error(apiError(err, '图谱加载失败'))
  } finally {
    graphLoading.value = false
  }
}

async function extractGraph() {
  graphLoading.value = true
  try {
    const { data } = await client.post<{ entities: number; relations: number }>('/knowledge/graph/extract')
    notify.ok(`已抽取 ${data.entities} 个实体、${data.relations} 条关系`)
    await loadGraph()
  } catch (err) {
    notify.error(apiError(err, '抽取失败'))
  } finally {
    graphLoading.value = false
  }
}

function openDetail(row: DocumentRow) {
  detail.value = row
  detailOpen.value = true
}

/**
 * 文档工作台入口：抽屉只做快速一瞥，真正的正文/表格/版本在独立路由里。
 * 用命名路由跳转，参数走 query，刷新后仍能还原定位。
 */
function openDocument(row: DocumentRow) {
  void router.push({ name: 'document', params: { id: row.id } })
}

function openDeepLink(link: string) {
  const parsed = parseDeepLink(link)
  if (!parsed) {
    notify.error('引用链接无法解析')
    return
  }
  void router.push({
    name: 'document',
    params: { id: parsed.documentId },
    query: {
      chunk: parsed.chunkId || undefined,
      page: parsed.page ?? undefined,
      paragraph: parsed.paragraph ?? undefined,
    },
  })
}

watch(
  () => route.query,
  (query) => {
    if (query.upload === '1') {
      uploadOpen.value = true
      void router.replace({ path: '/knowledge' })
    }
    if (typeof query.doc === 'string' && query.doc) {
      const found = documents.value.find((item) => item.id === query.doc)
      if (found) openDetail(found)
    }
  },
)

onMounted(async () => {
  await loadDocuments()
  if (route.query.upload === '1') {
    uploadOpen.value = true
    void router.replace({ path: '/knowledge' })
  }
  const docParam = route.query.doc
  if (typeof docParam === 'string' && docParam) {
    const found = documents.value.find((item) => item.id === docParam)
    if (found) openDetail(found)
  }
})
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="KNOWLEDGE"
        title="知识库"
        description="把资料放进来，任务的回答会附上可核对的出处。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="loadDocuments">刷新</LButton>
          <LButton size="sm" variant="outline" @click="textOpen = true">文本入库</LButton>
          <LButton size="sm" variant="solid" @click="uploadOpen = true">上传文档</LButton>
        </template>
        <template #meta>
          <span class="meta">文档 {{ documents.length }}</span>
          <span class="meta">分块 {{ documents.reduce((sum, item) => sum + item.chunk_count, 0) }}</span>
          <span class="meta">支持 md / txt / pdf / docx / xlsx / pptx</span>
        </template>
      </PageHeader>

      <LAsyncState
        :error="errorText"
        :unknown="unknownError"
        context="知识库"
        @retry="loadDocuments"
        @refresh="loadDocuments"
      />

      <p v-if="searchError" class="alert" role="alert">{{ searchError }}</p>

      <div class="corpus">
        <span class="state-cell">
          <LLamp :state="corpusChannel.state" />
          <b>检索模型来源</b> {{ corpusChannel.label }}
        </span>
        <span class="corpus__note">
          语义检索需要配置嵌入模型；未配置时按词面匹配，命中结果同样会标注来源段落。
        </span>
      </div>

      <LTabs
        v-model="tab"
        :items="[
          { key: 'documents', label: '文档', hint: String(documents.length) },
          { key: 'search', label: '检索' },
          { key: 'graph', label: '图谱', hint: graph ? String(graph.nodes.length) : '' },
        ]"
      >
        <template #documents>
          <LTable label="知识库"
            :columns="columns"
            :rows="documents as unknown as Record<string, unknown>[]"
            :loading="loading"
            empty="还没有文档。点右上角「上传文档」或「文本入库」。"
          >
            <template #cell-title="{ row }">
              <button type="button" class="doc-link" @click="openDetail(row as unknown as DocumentRow)">
                {{ (row as unknown as DocumentRow).title }}
              </button>
            </template>
            <template #cell-source_type="{ row }">
              {{ typeLabel((row as unknown as DocumentRow).source_type) }}
            </template>
            <template #cell-embedding_channel="{ row }">
              <span class="state-cell">
                <LLamp :state="(row as unknown as DocumentRow).embedding_channel === 'semantic' ? 'ok' : 'warn'" />
                {{ channelLabel((row as unknown as DocumentRow).embedding_channel) }}
              </span>
            </template>
            <template #cell-size_bytes="{ row }">
              {{ bytes((row as unknown as DocumentRow).size_bytes) }}
            </template>
            <template #cell-created_at="{ row }">
              {{ when((row as unknown as DocumentRow).created_at) }}
            </template>
            <template #cell-actions="{ row }">
              <button type="button" class="doc-open" @click="openDocument(row as unknown as DocumentRow)">详情</button>
              <button type="button" class="doc-del" @click="remove(row as unknown as DocumentRow)">删除</button>
            </template>
          </LTable>
        </template>

        <template #search>
          <div class="search">
            <div class="search__bar">
              <LSearchInput
                ref="searchInput"
                v-model="searchQuery"
                :label="t('knowledge.searchLabel')"
                placeholder="例如：报销多久内提交"
                @submit="search"
              />
              <LSelect v-model="searchTopK" :options="topKOptions" size="sm" class="search__topk" />
              <LButton variant="outline" :loading="searching" @click="search">检索</LButton>
            </div>

            <div v-if="searchResult" class="search__meta">
              <span class="state-cell">
                <LLamp :state="retrievalTone === 'ok' ? 'ok' : 'warn'" />
                {{ retrievalLabel }}
              </span>
              <span class="meta">命中 {{ searchResult.hits.length }} 段</span>
              <span class="meta">查询 {{ searchResult.query }}</span>
              <span v-if="searchResult.fusion" class="meta">
                关键词 {{ searchResult.fusion.keyword_candidates }} / 向量 {{ searchResult.fusion.vector_candidates }} / 重排 {{ searchResult.fusion.rerank }}
              </span>
            </div>

            <p v-if="searchResult?.decision?.outcome === 'refuse'" class="refuse" role="alert">
              <LLamp state="warn" />
              {{ searchResult.decision.message }}
              <span class="meta">（{{ searchResult.decision.reason }}）</span>
            </p>
            <p v-else-if="searchResult?.decision?.verification_required" class="meta decision-note">
              {{ t('knowledge.verifyNote') }}{{ searchResult.decision.reason }}
            </p>
            <p v-else-if="searchResult?.decision" class="meta decision-note">
              已作答：{{ searchResult.decision.reason }}
            </p>

            <LEmpty
              v-if="!searchResult"
              compact
              title="输入问题进行检索"
              hint="未配置嵌入模型时会自动备用回答为关键词检索，结果上方会标明模型来源。"
            />
            <LEmpty v-else-if="searchResult.hits.length === 0" compact title="没有命中片段" hint="换一个说法，或先上传相关文档。" />
            <ul v-else class="hits">
              <li v-for="(hit, index) in searchResult.hits" :key="`${hit.document_id}-${index}`" class="hits__item">
                <div class="hits__head">
                  <span class="hits__rank meta">{{ String(index + 1).padStart(2, '0') }}</span>
                  <span class="hits__title">{{ hit.title }}</span>
                  <span class="hits__cite meta">{{ hit.citation }}</span>
                  <span class="hits__score meta">{{ (hit.final_score ?? hit.score).toFixed(3) }}</span>
                  <LButton size="sm" variant="plain" :loading="locating === (hit.chunk_id || hit.document_id)" @click="locateHit(hit)">
                    查看原文
                  </LButton>
                </div>
                <p class="hits__snippet">{{ hit.snippet }}</p>
              </li>
            </ul>

            <section v-if="located" class="located">
              <header class="located__head">
                <b>{{ located.title }}</b>
                <span class="meta is-mono">{{ located.deep_link }}</span>
                <LButton size="sm" variant="outline" @click="openDeepLink(located.deep_link)">在原文中定位</LButton>
                <LButton size="sm" variant="ghost" @click="located = null">收起</LButton>
              </header>
              <p class="located__text">{{ located.text }}</p>
            </section>
          </div>
        </template>

        <template #graph>
          <div class="graph">
            <div class="graph__bar">
              <span class="meta">按文档标题与标签抽取实体，同文档标签共现建立关系；只读视图，可在后端增删。</span>
              <span class="graph__acts">
                <LButton size="sm" variant="ghost" :loading="graphLoading" @click="loadGraph">刷新</LButton>
                <LButton size="sm" variant="outline" :loading="graphLoading" @click="extractGraph">抽取</LButton>
              </span>
            </div>
            <LEmpty v-if="!graph" compact title="还没有加载图谱" hint="点「刷新」读取已有实体与关系，或点「抽取」从当前文档生成。" />
            <LEmpty
              v-else-if="graph.nodes.length === 0"
              compact
              title="图谱为空"
              hint="先为文档打标签，再点「抽取」，系统会建立文档—标签与标签共现关系。"
            />
            <div v-else class="graph__grid">
              <div class="graph__col">
                <p class="meta">实体 {{ graph.nodes.length }}</p>
                <ul class="graph__list">
                  <li v-for="node in graph.nodes" :key="node.id">
                    <span class="is-mono meta">{{ node.type }}</span>
                    <span>{{ node.name }}</span>
                  </li>
                </ul>
              </div>
              <div class="graph__col">
                <p class="meta">关系 {{ graph.edges.length }}</p>
                <ul class="graph__list">
                  <li v-for="(edge, index) in graph.edges" :key="`${edge.from}-${edge.to}-${index}`">
                    <span class="is-mono meta">{{ edge.relation }}</span>
                    <span>{{ edge.from }} → {{ edge.to }}</span>
                  </li>
                </ul>
              </div>
            </div>
          </div>
        </template>
      </LTabs>
    </div>

    <LDialog
      v-model="uploadOpen"
      title="上传文档"
      description="支持 md / txt / pdf / docx / xlsx / pptx。扫描件与图片型 PDF 没有文本层，默认会被拒绝。"
    >
      <div class="stack">
        <LSwitch v-model="ocrFallback" label="扫描件走 OCR 识别" />
        <p class="meta">开启后先留存原文并标记待识别，再逐页识别；未配置 OCR 引擎时仍会拒绝。</p>
        <LDropzone
          :accept="ACCEPT"
          multiple
          :disabled="uploading"
          hint="单文件上限以服务端配置为准；可一次拖入多个"
          @files="uploadFiles"
        />
      </div>
      <p v-if="uploading" class="meta upload-hint">正在上传并解析，文档较多时需要一点时间…</p>
    </LDialog>

    <LDialog v-model="textOpen" title="文本入库" description="直接粘贴 Markdown 或纯文本，适合制度、FAQ 与会议纪要。">
      <div class="stack">
        <LField label="标题" name="title" :error="textEditor.errors.title" :hint="t('knowledge.titleHint')">
          <LInput v-model="textForm.title" placeholder="例如：差旅报销制度" />
        </LField>
        <LField label="类型">
          <LSelect v-model="textForm.source_type" :options="sourceOptions" />
        </LField>
        <LField label="内容" name="content" :error="textEditor.errors.content" required>
          <LTextarea v-model="textForm.content" :rows="8" placeholder="粘贴正文…" />
        </LField>
      </div>
      <template #footer>
        <LButton variant="ghost" @click="textOpen = false">取消</LButton>
        <LButton variant="solid" @click="addText">入库</LButton>
      </template>
    </LDialog>

    <LDrawer v-model="detailOpen" title="文档详情" :description="detail?.filename">
      <dl v-if="detail" class="detail">
        <div><dt class="meta">标题</dt><dd>{{ detail.title }}</dd></div>
        <div><dt class="meta">类型</dt><dd>{{ detail.source_type }}</dd></div>
        <div>
          <dt class="meta">状态</dt>
          <dd>
            {{ statusLabel(detail.status) }}
            <span v-if="detail.status === 'indexing'" class="meta">
              {{ (detail.indexed_chunks ?? 0).toLocaleString() }} / {{ detail.chunk_count.toLocaleString() }}
              · {{ Math.round((detail.index_progress ?? 0) * 100) }}%
            </span>
          </dd>
        </div>
        <div><dt class="meta">分块</dt><dd>{{ detail.chunk_count }}</dd></div>
        <div><dt class="meta">检索模型来源</dt><dd>{{ detail.embedding_channel }}</dd></div>
        <div v-if="detail.error"><dt class="meta">{{ t('knowledge.indexNote') }}</dt><dd>{{ detail.error }}</dd></div>
        <div><dt class="meta">可见性</dt><dd>{{ detail.visibility }}</dd></div>
        <div><dt class="meta">大小</dt><dd>{{ bytes(detail.size_bytes) }}</dd></div>
        <div><dt class="meta">入库时间</dt><dd>{{ when(detail.created_at) }}</dd></div>
        <div><dt class="meta">ID</dt><dd class="is-mono">{{ detail.id }}</dd></div>
      </dl>
      <template #footer>
        <LButton
           v-if="detail && detail.needs_index"
          size="sm"
          :loading="retryingIndex"
          @click="retryIndex(detail)"
        >
          {{ t('knowledge.retryIndex') }}
        </LButton>
        <LButton size="sm" variant="solid" @click="detail && openDocument(detail)">打开完整详情</LButton>
      </template>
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

.refuse {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin: var(--sp-3) 0 0;
  padding: var(--sp-3) var(--sp-4);
  border-left: 2px solid var(--c-warn);
  background: var(--c-surface-2);
  color: var(--c-text);
  font-size: var(--fs-sm);
}

.decision-note {
  margin: var(--sp-2) 0 0;
}

.located {
  margin-top: var(--sp-4);
  padding: var(--sp-4);
  border: 1px solid var(--c-line);
  background: var(--c-surface);
}

.located__head {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-bottom: var(--sp-2);
}

.located__text {
  margin: 0;
  white-space: pre-wrap;
  line-height: var(--lh-body);
  font-size: var(--fs-sm);
}

.graph__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  margin-bottom: var(--sp-3);
}

.graph__acts {
  display: flex;
  gap: var(--sp-2);
}

.graph__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-5);
}

.graph__list {
  list-style: none;
  margin: var(--sp-2) 0 0;
  padding: 0;
}

.graph__list li {
  display: flex;
  gap: var(--sp-3);
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--c-line);
  font-size: var(--fs-sm);
}

@media (max-width: 760px) {
  .graph__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.doc-link {
  color: var(--c-text);
  font-size: var(--fs-sm);
  font-weight: 500;
  text-align: left;
}

.doc-link:hover {
  color: var(--c-accent);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.doc-link:active {
  color: var(--c-accent-press);
}

.doc-del {
  height: 26px;
  padding: 0 10px;
  border-radius: var(--r-1);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.doc-del:hover {
  background: var(--c-danger-wash);
  color: var(--c-danger);
}

.doc-open {
  height: 26px;
  margin-right: var(--sp-2);
  padding: 0 10px;
  border-radius: var(--r-1);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.doc-open:hover {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.search {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.search__bar {
  display: grid;
  grid-template-columns: 1fr 90px auto;
  gap: var(--sp-3);
  max-width: 720px;
}

.search__meta {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
}

.hits {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.hits__item {
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-left: 2px solid var(--c-accent-dim);
  border-radius: var(--r-1);
  background: var(--c-surface);
}

.hits__head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-4);
}

.hits__rank {
  color: var(--c-accent);
}

.hits__title {
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.hits__cite {
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hits__snippet {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  line-height: var(--lh-snug);
}

.stack {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.upload-hint {
  margin-top: var(--sp-3);
}

.detail {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.detail > div {
  display: grid;
  grid-template-columns: 96px 1fr;
  gap: var(--sp-4);
  padding-bottom: var(--sp-3);
  border-bottom: 1px solid var(--c-line);
}

.detail dd {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
  word-break: break-all;
}

@media (max-width: 720px) {
  .search__bar {
    grid-template-columns: 1fr;
  }
}

/* ---------- 深色科技主题适配 ---------- */
.corpus {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-3) var(--sp-5);
  margin-bottom: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
}

.corpus__note {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.hits__item {
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
}
</style>
