<script setup lang="ts">
/**
 * 表格块渲染：`cells` 是二维文本，`merged` 是 [row, col, rowspan, colspan]。
 * 合并区间要转成真实的 rowspan/colspan，否则多列表格会被渲染成错位的网格。
 * `heuristic=true` 表示后端按版式推断（无 sheet、有页码），界面上必须标出来，
 * 不能让用户以为那是原始表格结构。
 */
import { computed } from 'vue'

export interface DocTableRow {
  ordinal: number
  sheet: string
  page: number | null
  rows: number
  cols: number
  cells: string[][]
  merged: number[][]
  heuristic: boolean
}

const props = defineProps<{ table: DocTableRow }>()

interface Span {
  rowspan: number
  colspan: number
  covered: boolean
}

const spans = computed(() => {
  const grid: Span[][] = props.table.cells.map((row) =>
    row.map(() => ({ rowspan: 1, colspan: 1, covered: false })),
  )
  for (const [row, col, rowspan, colspan] of props.table.merged || []) {
    const cell = grid[row]?.[col]
    if (!cell) continue
    cell.rowspan = Math.max(1, rowspan)
    cell.colspan = Math.max(1, colspan)
    for (let r = row; r < row + cell.rowspan; r += 1) {
      for (let c = col; c < col + cell.colspan; c += 1) {
        if (r === row && c === col) continue
        if (grid[r]?.[c]) grid[r][c].covered = true
      }
    }
  }
  return grid
})
</script>

<template>
  <section class="doctable">
    <header class="doctable__head">
      <h3 class="doctable__title">
        表格 #{{ table.ordinal }}
        <span v-if="table.sheet" class="doctable__sheet">工作表 {{ table.sheet }}</span>
        <span v-if="table.page" class="doctable__sheet">第 {{ table.page }} 页</span>
      </h3>
      <span class="doctable__meta">
        {{ table.rows }} 行 × {{ table.cols }} 列
        <span v-if="table.heuristic" class="doctable__flag">启发式还原</span>
      </span>
    </header>
    <div class="doctable__scroll">
      <table class="doctable__grid">
        <tbody>
          <tr v-for="(row, rowIndex) in table.cells" :key="rowIndex">
            <template v-for="(cell, colIndex) in row" :key="colIndex">
              <td
                v-if="!spans[rowIndex][colIndex].covered"
                :rowspan="spans[rowIndex][colIndex].rowspan"
                :colspan="spans[rowIndex][colIndex].colspan"
              >
                {{ cell }}
              </td>
            </template>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.doctable {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  overflow: hidden;
}

.doctable__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border-bottom: 1px solid var(--c-line);
}

.doctable__title {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  font-size: var(--fs-sm);
  font-weight: 500;
}

.doctable__sheet,
.doctable__meta {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  font-weight: 400;
  color: var(--c-text-mute);
}

.doctable__flag {
  margin-left: var(--sp-3);
  padding: 1px 6px;
  border: 1px solid var(--c-warn-border);
  border-radius: var(--r-1);
  color: var(--c-warn);
}

.doctable__scroll {
  overflow: auto;
  max-height: 460px;
}

.doctable__grid {
  border-collapse: collapse;
  width: 100%;
  font-size: var(--fs-meta);
}

.doctable__grid td {
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--c-line);
  color: var(--c-text-dim);
  vertical-align: top;
  white-space: pre-wrap;
}
</style>
