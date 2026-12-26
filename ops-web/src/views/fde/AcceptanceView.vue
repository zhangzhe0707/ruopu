<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import LStat from '@design/ui/LStat.vue'
import LTable from '@design/ui/LTable.vue'
import { apiError } from '@/api/client'
import { getAcceptance } from '@/api/fde'
import { when } from '@/lib/format'
import {
  acceptanceTiles,
  engineStageLabel,
  formatDuration,
  runKindLabel,
  runStatusTone,
  stageLabel,
  type AcceptanceBoard,
  type FdeRun,
} from '@/lib/fde'

const board = ref<AcceptanceBoard | null>(null)
const loading = ref(true)
const errorText = ref('')

const tiles = computed(() => (board.value ? acceptanceTiles(board.value) : []))
const stageMax = computed(() =>
  Math.max(1, ...(board.value?.projects.by_stage ?? []).map((row) => row.count)),
)

const columns = [
  { key: 'kind', title: '类型', width: '80px' },
  { key: 'status', title: '结果', width: '110px' },
  { key: 'current_stage', title: '阶段', width: '100px' },
  { key: 'version_to', title: '版本', width: '120px', mono: true },
  { key: 'duration_ms', title: '耗时', width: '90px', mono: true },
  { key: 'started_at', title: '开始', width: '120px', mono: true },
]

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    board.value = await getAcceptance()
  } catch (err) {
    errorText.value = apiError(err, '验收看板读取失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="fde">
    <header class="head">
      <div>
        <p class="kicker">ACCEPTANCE &amp; HANDOVER</p>
        <h1 class="head__title">验收看板</h1>
        <p class="head__lede">所有客户的阶段分布、待推进的必检项、失败运行与证据存量。</p>
      </div>
    </header>

    <p v-if="errorText" class="error">{{ errorText }}</p>
    <LSkeleton v-if="loading" :rows="6" />
    <template v-else-if="board">
      <section class="tiles">
        <LStat v-for="tile in tiles" :key="tile.label" :label="tile.label" :value="tile.value" :tone="tile.tone" />
        <LStat label="证据总数" :value="board.evidence.total" tone="neutral" />
      </section>

      <section class="panel">
        <h3 class="panel__title">阶段分布</h3>
        <ul class="bars">
          <li v-for="row in board.projects.by_stage" :key="row.stage" class="bars__row">
            <span class="bars__label">{{ row.label }}</span>
            <span class="bars__track">
              <span class="bars__fill" :style="{ width: `${Math.round((row.count / stageMax) * 100)}%` }" />
            </span>
            <span class="bars__num is-mono">{{ row.count }}</span>
          </li>
        </ul>
      </section>

      <section class="panel">
        <h3 class="panel__title">最近部署运行</h3>
        <LEmpty v-if="!board.runs.recent.length" compact title="还没有运行记录" hint="CLI 上报或证据包导入后会出现。" />
        <LTable label="最近部署运行" v-else :columns="columns" :rows="board.runs.recent as unknown as Record<string, unknown>[]" dense>
          <template #cell-kind="{ row }">{{ runKindLabel((row as unknown as FdeRun).kind) }}</template>
          <template #cell-status="{ row }">
            <span class="state-cell">
              <LLamp :state="runStatusTone((row as unknown as FdeRun).status)" />
              {{ (row as unknown as FdeRun).status }}
            </span>
          </template>
          <template #cell-current_stage="{ row }">{{ engineStageLabel((row as unknown as FdeRun).current_stage) }}</template>
          <template #cell-version_to="{ row }">{{ (row as unknown as FdeRun).version_to || '—' }}</template>
          <template #cell-duration_ms="{ row }">{{ formatDuration((row as unknown as FdeRun).duration_ms) }}</template>
          <template #cell-started_at="{ row }">{{ when((row as unknown as FdeRun).started_at) }}</template>
        </LTable>
      </section>
    </template>
  </div>
</template>

<style scoped>
.fde {
  padding: var(--sp-6);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.kicker {
  font-family: var(--f-mono);
  font-size: 10px;
  letter-spacing: var(--ls-micro);
  color: var(--c-text-mute);
}

.head__title {
  margin-top: var(--sp-2);
  font-family: var(--f-display);
  font-size: var(--fs-display);
}

.head__lede {
  margin-top: var(--sp-2);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: var(--sp-3);
}

.panel {
  border: 1px solid var(--c-line);
  background: var(--c-surface);
  padding: var(--sp-4);
}

.panel__title {
  font-family: var(--f-display);
  font-size: var(--fs-sm);
  margin-bottom: var(--sp-3);
}

.bars {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.bars__row {
  display: grid;
  grid-template-columns: 90px 1fr 40px;
  align-items: center;
  gap: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.bars__track {
  height: 8px;
  background: var(--c-surface-2);
  border: 1px solid var(--c-line);
}

.bars__fill {
  display: block;
  height: 100%;
  background: var(--c-accent);
}

.bars__num {
  text-align: right;
}

.error {
  color: var(--c-danger);
  font-size: var(--fs-sm);
}
</style>
