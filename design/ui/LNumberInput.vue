<script setup lang="ts">
/**
 * 数值输入：配额、限额、超时、并发、阈值。
 *
 * 与 `<input type="number">` 的差别是「不替用户做决定」：越界不静默夹紧，
 * 只标记非法并保留原输入，让用户看见自己填了什么；失焦时才按 precision 归一
 * 小数位。空值一律传 `null`——配额里的 0（禁用）与「未设置」（继承）是两件事。
 */
import { computed, ref, useAttrs, watch } from 'vue'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

defineOptions({ inheritAttrs: false })

const props = withDefaults(
  defineProps<{
    modelValue?: number | null
    min?: number
    max?: number
    step?: number
    precision?: number
    unit?: string
    invalid?: boolean
    disabled?: boolean
    placeholder?: string
  }>(),
  { modelValue: null, invalid: false, disabled: false, placeholder: '' },
)

const emit = defineEmits<{ 'update:modelValue': [number | null]; blur: [] }>()

const attrs = useAttrs()
const field = useFieldA11y()
const text = ref(props.modelValue === null || props.modelValue === undefined ? '' : String(props.modelValue))
const touched = ref(false)

watch(
  () => props.modelValue,
  (next) => {
    const display = next === null || next === undefined ? '' : String(next)
    if (parse(text.value) !== next) text.value = display
  },
)

function parse(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const value = Number(trimmed)
  return Number.isFinite(value) ? value : null
}

const outOfRange = computed(() => {
  const value = parse(text.value)
  if (value === null) return false
  if (props.min !== undefined && value < props.min) return true
  if (props.max !== undefined && value > props.max) return true
  return false
})

const numeric = computed(() => parse(text.value))
const shownInvalid = computed(() => props.invalid || (touched.value && outOfRange.value))
const boundAttrs = computed(() => ({
  ...Object.fromEntries(Object.entries(attrs).filter(([key]) => !['class', 'style'].includes(key))),
  ...controlA11yAttrs(field, { invalid: shownInvalid.value }),
}))

function onInput(event: Event) {
  const value = (event.target as HTMLInputElement).value
  text.value = value
  if (!outOfRange.value) emit('update:modelValue', parse(value))
}

function onBlur() {
  touched.value = true
  const value = parse(text.value)
  if (value !== null && props.precision !== undefined) {
    const fixed = Number(value.toFixed(props.precision))
    text.value = String(fixed)
    emit('update:modelValue', fixed)
  }
  emit('blur')
}
</script>

<template>
  <span class="lnum" :class="{ 'is-invalid': shownInvalid, 'is-disabled': disabled }">
    <input
      v-bind="boundAttrs"
      class="lnum__input"
      type="text"
      inputmode="decimal"
      :value="text"
      :placeholder="placeholder"
      :disabled="disabled"
      :step="step"
      :aria-invalid="shownInvalid ? 'true' : undefined"
      @input="onInput"
      @blur="onBlur"
    />
    <em v-if="unit" class="lnum__unit">{{ unit }}</em>
  </span>
  <p v-if="touched && outOfRange" class="lnum__hint" role="alert">
    需在 {{ min ?? '不限' }}–{{ max ?? '不限' }} 之间
  </p>
</template>

<style scoped>
.lnum {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  height: var(--h-ctl);
  padding: 0 var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  width: 100%;
}

.lnum:focus-within {
  border-color: var(--c-accent);
}

.lnum.is-invalid {
  border-color: var(--c-danger);
}

.lnum.is-disabled {
  background: var(--c-surface-2);
}

.lnum__input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--c-text);
  font-family: var(--f-mono);
  font-size: var(--fs-sm);
  font-variant-numeric: tabular-nums;
}

.lnum__input:focus {
  outline: none;
}

.lnum__unit {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  font-style: normal;
}

.lnum__hint {
  margin-top: var(--sp-1);
  font-size: var(--fs-meta);
  color: var(--c-danger);
}
</style>
