<script setup lang="ts">
import { computed, ref, useAttrs, watch } from 'vue'
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

const props = withDefaults(
  defineProps<{
    modelValue?: string
    placeholder?: string
    disabled?: boolean
    clearable?: boolean
  }>(),
  { modelValue: '', placeholder: '选择日期', disabled: false, clearable: true },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()

const attrs = useAttrs()
const field = useFieldA11y()
// PopoverRoot 不渲染 DOM，属性透传没有落点：关掉默认透传，显式绑到触发器
defineOptions({ inheritAttrs: false })
const triggerFallthrough = computed(() => {
  const { class: _class, style: _style, ...rest } = attrs
  return rest
})
const triggerAttrs = computed(() => controlA11yAttrs(field, { id: attrs.id as string | undefined }))
const boundAttrs = computed(() => ({ ...triggerFallthrough.value, ...triggerAttrs.value }))

const open = ref(false)
const cursor = ref(startOfMonth(props.modelValue || todayISO()))

watch(
  () => props.modelValue,
  (value) => {
    if (value) cursor.value = startOfMonth(value)
  },
)

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']

function pad(value: number) {
  return String(value).padStart(2, '0')
}

function todayISO() {
  const now = new Date()
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

function startOfMonth(iso: string) {
  const parsed = iso ? new Date(`${iso}T00:00:00`) : new Date()
  const base = Number.isNaN(parsed.getTime()) ? new Date() : parsed
  return `${base.getFullYear()}-${pad(base.getMonth() + 1)}-01`
}

function parts(iso: string) {
  const [year, month] = iso.split('-').map(Number)
  return { year, month }
}

const title = computed(() => {
  const { year, month } = parts(cursor.value)
  return `${year} 年 ${pad(month)} 月`
})

/**
 * 日期格子的可访问名必须是完整日期。
 * 只读「5」的按钮对读屏用户毫无意义——他听不到月份，也听不到是几几年。
 */
function cellLabel(iso: string, day: number): string {
  if (!iso) return ''
  const { year, month } = parts(iso)
  return `${year} 年 ${month} 月 ${day} 日`
}

const grid = computed(() => {
  const { year, month } = parts(cursor.value)
  const first = new Date(year, month - 1, 1)
  const offset = (first.getDay() + 6) % 7
  const total = new Date(year, month, 0).getDate()
  const cells: { iso: string; day: number; outside: boolean }[] = []
  for (let i = 0; i < offset; i += 1) cells.push({ iso: '', day: 0, outside: true })
  for (let day = 1; day <= total; day += 1) {
    cells.push({ iso: `${year}-${pad(month)}-${pad(day)}`, day, outside: false })
  }
  while (cells.length % 7 !== 0) cells.push({ iso: '', day: 0, outside: true })
  return cells
})

function shift(months: number) {
  const { year, month } = parts(cursor.value)
  const next = new Date(year, month - 1 + months, 1)
  cursor.value = `${next.getFullYear()}-${pad(next.getMonth() + 1)}-01`
}

function pick(iso: string) {
  if (!iso) return
  emit('update:modelValue', iso)
  open.value = false
}

function clear() {
  emit('update:modelValue', '')
  open.value = false
}
</script>

<template>
  <PopoverRoot v-model:open="open">
    <PopoverTrigger
      v-bind="boundAttrs"
      class="ldate__trigger"
      :disabled="disabled"
    >
      <span class="ldate__value" :class="{ 'is-placeholder': !modelValue }">
        {{ modelValue || placeholder }}
      </span>
      <span class="ldate__icon" aria-hidden="true">▦</span>
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent class="ldate__panel" :side-offset="4" align="start" aria-label="选择日期">
        <header class="ldate__head">
          <button type="button" class="ldate__nav" aria-label="上一个月" @click="shift(-1)">‹</button>
          <span class="ldate__title" aria-live="polite">{{ title }}</span>
          <button type="button" class="ldate__nav" aria-label="下一个月" @click="shift(1)">›</button>
        </header>
        <div class="ldate__week" aria-hidden="true">
          <span v-for="day in WEEKDAYS" :key="day">{{ day }}</span>
        </div>
        <div class="ldate__grid" role="group" aria-label="日期">
          <button
            v-for="(cell, index) in grid"
            :key="`${cell.iso}-${index}`"
            type="button"
            class="ldate__cell"
            :aria-label="cellLabel(cell.iso, cell.day) || undefined"
            :aria-current="cell.iso && cell.iso === todayISO() ? 'date' : undefined"
            :aria-pressed="cell.iso && cell.iso === modelValue ? true : undefined"
            :class="{
              'is-outside': cell.outside,
              'is-selected': cell.iso && cell.iso === modelValue,
              'is-today': cell.iso === todayISO(),
            }"
            :disabled="cell.outside"
            @click="pick(cell.iso)"
          >
            {{ cell.day || '' }}
          </button>
        </div>
        <footer class="ldate__foot">
          <button type="button" class="ldate__action" @click="pick(todayISO())">今天</button>
          <button v-if="clearable" type="button" class="ldate__action" @click="clear">清除</button>
        </footer>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>

<style scoped>
.ldate__trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  width: 100%;
  height: var(--h-ctl);
  padding: 0 var(--sp-4);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-sunken);
  font-size: var(--fs-sm);
  color: var(--c-text);
  text-align: left;
}

.ldate__trigger[data-state='open'] {
  border-color: var(--c-accent);
}

.ldate__value {
  font-family: var(--f-mono);
  font-variant-numeric: tabular-nums;
  font-size: var(--fs-sm);
}

.ldate__value.is-placeholder {
  font-family: var(--f-sans);
  color: var(--c-text-mute);
}

.ldate__icon {
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
}
</style>

<!--
  面板经 PopoverPortal 出去，PopoverContent 是组件根节点，拿不到作用域属性；
  面板内部元素虽然来自本模板，但样式若留在 scoped 块里会和面板类脱节。
  整段面板样式放全局，靠 .ldate__ 前缀隔离。
-->
<style>

.ldate__panel {
  z-index: var(--z-popover);
  width: 216px;
  padding: var(--sp-3);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-2);
  background: var(--c-surface-2);
}

.ldate__panel[data-state='open'] {
  animation: ldate-in var(--dur-2) var(--ease-out);
}

@keyframes ldate-in {
  from {
    opacity: 0;
    scale: 0.97;
  }
}

.ldate__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 var(--sp-1) var(--sp-3);
}

.ldate__nav {
  width: 20px;
  height: 20px;
  color: var(--c-text-mute);
  border-radius: var(--r-1);
  font-size: var(--fs-body);
}

.ldate__nav:hover {
  color: var(--c-accent);
  background: var(--c-surface-3);
}

.ldate__nav:active {
  background: var(--c-line);
}

.ldate__title {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  letter-spacing: 0.04em;
  color: var(--c-text-dim);
}

.ldate__week,
.ldate__grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 1px;
}

.ldate__week span {
  text-align: center;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  padding-bottom: var(--sp-1);
}

.ldate__cell {
  height: 24px;
  border-radius: var(--r-1);
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.ldate__cell:hover:not(:disabled) {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.ldate__cell:active:not(:disabled) {
  background: var(--c-accent-wash);
  color: var(--c-accent);
}

.ldate__cell.is-outside {
  visibility: hidden;
}

.ldate__cell.is-today {
  color: var(--c-accent);
}

.ldate__cell.is-selected {
  background: var(--c-accent);
  color: var(--c-text-invert);
}

.ldate__foot {
  display: flex;
  gap: var(--sp-4);
  padding-top: var(--sp-3);
  margin-top: var(--sp-2);
  border-top: 1px solid var(--c-line);
}

.ldate__action {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--c-text-mute);
}

.ldate__action:hover {
  color: var(--c-accent);
}

.ldate__action:active {
  color: var(--c-accent-press);
}
</style>
