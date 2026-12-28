<script setup lang="ts">
export interface LColumn {
  key: string
  title: string
  width?: string
  align?: 'left' | 'right' | 'center'
  mono?: boolean
  grow?: boolean
}

withDefaults(
  defineProps<{
    columns: LColumn[]
    rows: Record<string, unknown>[]
    rowKey?: string
    empty?: string
    loading?: boolean
    dense?: boolean
    /** 当前行：左侧显示 2px 信号橙竖线（账页式定位，不做整行高亮） */
    currentKey?: string
    /** 表格的可访问名。多个表格并排时必填，否则读屏软件只会说「表格」。 */
    label?: string
  }>(),
  { rowKey: 'id', empty: '暂无数据', loading: false, dense: false, currentKey: '', label: '' },
)

defineEmits<{ rowClick: [Record<string, unknown>] }>()

/**
 * 首列永远左对齐（它通常是名称，右对齐会让整张表看起来错位），
 * 其余数字、编号列右对齐，文本列左对齐。
 */
function columnAlign(column: LColumn, index = 0): 'left' | 'right' | 'center' {
  if (column.align) return column.align
  if (index === 0) return 'left'
  return column.mono ? 'right' : 'left'
}
</script>

<template>
  <div class="ltable" :class="{ 'is-dense': dense }">
    <table :aria-label="label || undefined" :aria-busy="loading ? 'true' : undefined">
      <thead>
        <tr>
          <th
            v-for="(column, index) in columns"
            :key="column.key"
            scope="col"
            :style="{ width: column.width }"
            :class="[`is-${columnAlign(column, index)}`, { 'is-mono': column.mono }]"
          >
            {{ column.title }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="loading">
          <!-- aria-live：数据到位前读屏用户需要知道「还在读」，而不是面对一张空表 -->
          <td :colspan="columns.length" class="ltable__state" aria-live="polite">读取中…</td>
        </tr>
        <tr v-else-if="rows.length === 0">
          <td :colspan="columns.length" class="ltable__state">{{ empty }}</td>
        </tr>
        <tr
          v-for="row in rows"
          v-else
          :key="String(row[rowKey])"
          class="ltable__row"
          :class="{ 'is-current': currentKey && String(row[rowKey]) === String(currentKey) }"
          @click="$emit('rowClick', row)"
        >
          <td
            v-for="(column, index) in columns"
            :key="column.key"
            :data-label="column.title"
            :class="[`is-${columnAlign(column, index)}`, { 'is-mono': column.mono }]"
          >
            <div class="ltable__cell">
              <slot :name="`cell-${column.key}`" :row="row" :value="row[column.key]">
                {{ row[column.key] ?? '—' }}
              </slot>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.ltable {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  overflow: auto;
  background: var(--c-surface);
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);
}

thead th {
  height: var(--h-row-head);
  padding: 0 var(--sp-4);
  border-bottom: 1px solid var(--c-line);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
  text-align: left;
  white-space: nowrap;
}

tbody td {
  height: var(--h-row);
  padding: 0 var(--sp-4);
  border-bottom: 1px solid var(--c-line);
  color: var(--c-text-dim);
  vertical-align: middle;
}

.is-dense tbody td {
  height: 24px;
  font-size: var(--fs-meta);
}

.ltable__row {
  cursor: default;
}

.ltable__row:hover td {
  background: var(--c-surface-2);
  color: var(--c-text);
}

/* 按下反馈只给可点击的行：cursor 是 pointer 的那些（视图里通过 class 加） */
.ltable__row:active td {
  background: var(--c-surface-3);
}

/* 当前行：只在首格左侧画 2px 信号线，其余保持安静 */
.ltable__row.is-current td:first-child {
  position: relative;
}

.ltable__row.is-current td:first-child::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 2px;
  background: var(--c-signal);
}

.ltable__row.is-current td {
  background: var(--c-accent-wash);
  color: var(--c-text);
}

tbody tr:last-child td {
  border-bottom: 0;
}

.ltable__state {
  height: var(--h-row);
  text-align: center;
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
}

.is-right {
  text-align: right;
}

.is-center {
  text-align: center;
}

.is-mono {
  font-family: var(--f-mono);
  font-variant-numeric: tabular-nums;
}

.ltable__cell {
  min-width: 0;
}

/*
 * 窄屏把表格行折叠成卡片：每格一行「列名 + 值」。
 * 继续用原生 table/tr/td，只改展示方式；thead 隐藏，读屏仍能拿到
 * 表头与单元格的语义。操作按钮随卡片展开，不再被横向滚动裁掉。
 */
@media (max-width: 760px) {
  .ltable {
    overflow: visible;
    border: 0;
    border-radius: 0;
    background: transparent;
  }

  .ltable table,
  .ltable tbody,
  .ltable tr,
  .ltable td {
    display: block;
    width: 100%;
  }

  .ltable thead {
    display: none;
  }

  .ltable tbody tr.ltable__row {
    margin-bottom: var(--sp-3);
    padding: var(--sp-3) var(--sp-4);
    border: 1px solid var(--c-line);
    border-radius: var(--r-2);
    background: var(--c-surface);
  }

  .ltable tbody tr.ltable__row:last-child {
    margin-bottom: 0;
  }

  .ltable tbody tr.ltable__row td {
    display: grid;
    grid-template-columns: 88px minmax(0, 1fr);
    align-items: start;
    gap: var(--sp-3);
    height: auto;
    min-height: 30px;
    padding: 6px 0;
    border-bottom: 1px solid var(--c-line);
    text-align: left;
    white-space: normal;
    overflow-wrap: anywhere;
  }

  .ltable tbody tr.ltable__row td::before {
    content: attr(data-label);
    color: var(--c-text-mute);
    font-family: var(--f-body);
    font-size: var(--fs-meta);
    font-weight: 400;
    line-height: 1.5;
  }

  .ltable tbody tr.ltable__row td[data-label=""] {
    grid-template-columns: minmax(0, 1fr);
  }

  .ltable tbody tr.ltable__row td[data-label=""]::before {
    content: none;
  }

  .ltable tbody tr.ltable__row td:last-child {
    border-bottom: 0;
    padding-bottom: 0;
  }

  .ltable tbody tr.ltable__row.is-current {
    border-color: var(--c-accent-border);
    background: var(--c-accent-wash);
  }

  .ltable tbody tr.ltable__row.is-current td {
    background: transparent;
  }

  .ltable tbody tr.ltable__row.is-current td:first-child::before {
    position: static;
    width: auto;
    content: attr(data-label);
    background: transparent;
  }

  .ltable tbody tr:not(.ltable__row) td {
    display: block;
    padding: var(--sp-4) 0;
    border: 1px solid var(--c-line);
    border-radius: var(--r-2);
    background: var(--c-surface);
    text-align: center;
  }

  .ltable tbody tr:not(.ltable__row) td::before {
    content: none;
  }
}
</style>
