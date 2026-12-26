<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import LStat from '@design/ui/LStat.vue'
import LTable from '@design/ui/LTable.vue'
import { apiError } from '@/api/client'
import { getAcceptance, listProjects } from '@/api/fde'
import { when } from '@/lib/format'
import {
  STAGES,
  acceptanceTiles,
  projectStatusLabel,
  projectTone,
  stageLabel,
  type AcceptanceBoard,
  type FdeProject,
} from '@/lib/fde'

const router = useRouter()
const keyword = ref('')
const stage = ref('')
const rows = ref<FdeProject[]>([])
const total = ref(0)
const board = ref<AcceptanceBoard | null>(null)
const loading = ref(true)
const errorText = ref('')

const columns = [
  { key: 'code', title: '项目', grow: true },
  { key: 'mode', title: '形态', width: '90px' },
  { key: 'stage', title: '当前阶段', width: '110px' },
  { key: 'status', title: '状态', width: '110px' },
  { key: 'owner', title: '负责人', width: '120px' },
  { key: 'updated_at', title: '更新', width: '120px', mono: true },
]

const tiles = computed(() => (board.value ? acceptanceTiles(board.value) : []))

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const [list, overview] = await Promise.all([
      listProjects({ keyword: keyword.value, stage: stage.value, page: 1, pageSize: 50 }),
      getAcceptance(),
    ])
    rows.value = list.items
    total.value = list.total
    board.value = overview
  } catch (err) {
    errorText.value = apiError(err, '实施台账读取失败')
  } finally {
    loading.value = false
  }
}

function pickStage(value: string) {
  stage.value = value
  void load()
}

function open(row: FdeProject) {
  void router.push({ name: 'fde-project', params: { id: row.id } })
}

onMounted(load)
</script>

<template>
  <div class="fde">
    <header class="head">
      <div>
        <p class="kicker">FORWARD DEPLOYED ENGINEERING</p>
        <h1 class="head__title">实施台账</h1>
        <p class="head__lede">
          每个客户一行：走到哪一段、出口条件过没过、部署运行卡在哪一步。推进必须携带证据，只改状态会被拒绝。
        </p>
      </div>
      <div class="head__actions">
        <LButton variant="outline" @click="load">刷新</LButton>
        <LButton variant="solid" @click="router.push({ name: 'fde-new' })">新建实施项目</LButton>
      </div>
    </header>

    <section v-if="tiles.length" class="tiles">
      <LStat
        v-for="tile in tiles"
        :key="tile.label"
        :label="tile.label"
        :value="tile.value"
        :tone="tile.tone"
      />
    </section>

    <section class="filters">
      <LInput v-model="keyword" placeholder="按项目编号或客户名搜索" @enter="load" />
      <div class="chips">
        <button type="button" class="chip" :class="{ 'is-on': stage === '' }" @click="pickStage('')">全部</button>
        <button
          v-for="key in STAGES"
          :key="key"
          type="button"
          class="chip"
          :class="{ 'is-on': stage === key }"
          @click="pickStage(key)"
        >
          {{ stageLabel(key) }}
        </button>
      </div>
    </section>

    <p v-if="errorText" class="error">{{ errorText }}</p>

    <LSkeleton v-if="loading" :rows="6" />
    <LEmpty
      v-else-if="!rows.length"
      title="还没有实施项目"
      hint="新建项目后，工作台会给出实施令牌与第一条 CLI 命令。"
    >
      <LButton variant="solid" @click="router.push({ name: 'fde-new' })">新建实施项目</LButton>
    </LEmpty>
    <section v-else class="table">
      <LTable label="实施台账"
        :columns="columns"
        :rows="rows as unknown as Record<string, unknown>[]"
        @row-click="(row) => open(row as unknown as FdeProject)"
      >
        <template #cell-code="{ row }">
          <span class="code is-mono">{{ (row as unknown as FdeProject).code }}</span>
          <span class="customer">{{ (row as unknown as FdeProject).customer_name }}</span>
        </template>
        <template #cell-mode="{ row }">
          {{ (row as unknown as FdeProject).mode === 'saas' ? 'SaaS' : '私有化' }}
        </template>
        <template #cell-stage="{ row }">{{ stageLabel((row as unknown as FdeProject).stage) }}</template>
        <template #cell-status="{ row }">
          <span class="state-cell">
            <LLamp :state="projectTone((row as unknown as FdeProject).status)" />
            {{ projectStatusLabel((row as unknown as FdeProject).status) }}
          </span>
        </template>
        <template #cell-owner="{ row }">{{ (row as unknown as FdeProject).owner || '—' }}</template>
        <template #cell-updated_at="{ row }">{{ when((row as unknown as FdeProject).updated_at) }}</template>
      </LTable>
      <p class="foot">共 {{ total }} 个项目</p>
    </section>
  </div>
</template>

<style scoped>
.fde {
  padding: var(--sp-6);
}

.head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-6);
  flex-wrap: wrap;
  margin-bottom: var(--sp-5);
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
  letter-spacing: var(--ls-display);
}

.head__lede {
  margin-top: var(--sp-2);
  max-width: 66ch;
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.head__actions {
  display: flex;
  gap: var(--sp-2);
}

.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: var(--sp-3);
  margin-bottom: var(--sp-4);
}

.filters {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
  margin-bottom: var(--sp-3);
}

.chips {
  display: flex;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.chip {
  height: var(--h-ctl);
  padding: 0 var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  color: var(--c-text-dim);
  font-size: var(--fs-meta);
}

.chip.is-on {
  border-color: var(--c-accent);
  color: var(--c-text);
  background: var(--c-accent-wash);
}

.table {
  border: 1px solid var(--c-line);
  background: var(--c-surface);
}

.code {
  display: block;
  color: var(--c-text);
}

.customer {
  display: block;
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.foot {
  padding: var(--sp-3) var(--sp-4);
  border-top: 1px solid var(--c-line);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.error {
  margin-bottom: var(--sp-3);
  color: var(--c-danger);
  font-size: var(--fs-sm);
}
</style>
