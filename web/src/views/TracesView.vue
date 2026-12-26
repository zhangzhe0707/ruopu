<script setup lang="ts">
/** 链路追踪：按 trace_id 查看 span 树与耗时。 */
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import { apiError, client } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'

interface Span {
  trace_id: string
  span_id: string
  parent_id: string
  name: string
  status: string
  duration_ms: number
  attrs: Record<string, unknown>
  started_at: string | null
}

interface TraceRow {
  trace_id: string
  spans: number
  total_ms: number
  errors: number
  last_at: string
}

const route = useRoute()
const traces = ref<TraceRow[]>([])
const spans = ref<Span[]>([])
const selected = ref(String(route.query.trace ?? ''))
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)

async function loadList() {
  const { data } = await client.get<TraceRow[]>('/observability/traces', { params: { limit: 50 } })
  traces.value = data
  if (!selected.value && data.length) selected.value = data[0].trace_id
}

async function loadTrace() {
  if (!selected.value) return
  errorText.value = ''
  try {
    const { data } = await client.get<{ spans: Span[] }>(`/traces/${selected.value}`)
    spans.value = data.spans
  } catch (error) {
    const flags = flagsFrom(error, '读取链路失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
    spans.value = []
  }
}

async function select(traceId: string) {
  selected.value = traceId
  await loadTrace()
}

onMounted(async () => {
  loading.value = true
  try {
    await loadList()
    await loadTrace()
  } catch (error) {
    const flags = flagsFrom(error, '读取链路列表失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="TRACES"
        title="链路追踪"
        description="一次对话或一次运行对应一条链路；每个 span 记录名称、状态与耗时。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" :loading="loading" @click="loadList">刷新列表</LButton>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="3"
        context="Traces"
        @retry="loadList"
        @refresh="loadList"
      />

      <div v-else class="layout">
        <ul class="list">
          <li v-for="row in traces" :key="row.trace_id">
            <button
              type="button"
              class="item"
              :class="{ 'is-active': row.trace_id === selected }"
              @click="select(row.trace_id)"
            >
              <span class="mono">{{ row.trace_id.slice(-10) }}</span>
              <span class="sub">{{ row.spans }} span · {{ row.total_ms }}ms</span>
              <span v-if="row.errors" class="warn">{{ row.errors }} 异常</span>
            </button>
          </li>
        </ul>

        <section class="detail">
          <LEmpty v-if="!spans.length" title="没有 span" hint="选一条左侧链路，或先发起一次对话。" />
          <table v-else>
            <thead><tr><th scope="col">span</th><th scope="col">状态</th><th scope="col">耗时</th><th scope="col">开始</th></tr></thead>
            <tbody>
              <tr v-for="span in spans" :key="span.span_id">
                <td class="mono">{{ span.name }}</td>
                <td>
                  <span class="state-cell">
                    <i :class="['dot', span.status === 'ok' ? 'ok' : 'bad']" aria-hidden="true" />
                    {{ span.status }}
                  </span>
                </td>
                <td>{{ span.duration_ms }}ms</td>
                <td class="mono">{{ span.started_at ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.alert {
  padding: var(--sp-3) var(--sp-4);
  border-left: 3px solid var(--c-fault);
  background: var(--c-surface-2);
}

.layout {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: var(--sp-4);
}

.list {
  margin: 0;
  padding: 0;
  list-style: none;
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  max-height: 640px;
  overflow: auto;
}

.item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 10px 12px;
  border: 0;
  border-bottom: 1px solid var(--c-line);
  border-left: 2px solid transparent;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: var(--c-text);
}

.item.is-active {
  border-left-color: var(--c-accent);
  background: var(--c-surface-2);
}

.detail {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  padding: var(--sp-3);
  overflow: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);
}

th,
td {
  padding: 8px;
  border-bottom: 1px solid var(--c-line);
  text-align: left;
}

th {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  font-weight: 500;
}

.sub {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.warn {
  font-size: var(--fs-meta);
  color: var(--c-attention);
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-ok);
}

.dot.bad {
  background: var(--c-fault);
}

@media (max-width: 900px) {
  .layout {
    grid-template-columns: 1fr;
  }
}
</style>
