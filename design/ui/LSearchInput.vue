<script setup lang="ts">
/**
 * 搜索框：取值 + 去抖，不做前端过滤。
 *
 * 过滤一律留在页面层——构件若偷偷改数据，列表的分页与计数就会和检索结果
 * 对不上。这里只负责「用户停手 300ms 后抛一次值」和「回车立刻提交」。
 */
import { onBeforeUnmount, ref, useAttrs, watch } from 'vue'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

defineOptions({ inheritAttrs: false })

const props = withDefaults(
  defineProps<{
    modelValue?: string
    placeholder?: string
    delay?: number
    label: string
    disabled?: boolean
  }>(),
  { modelValue: '', placeholder: '搜索', delay: 300, disabled: false },
)

const emit = defineEmits<{ 'update:modelValue': [string]; submit: [string] }>()

const attrs = useAttrs()
const field = useFieldA11y()
const text = ref(props.modelValue)
let timer: ReturnType<typeof setTimeout> | null = null

watch(
  () => props.modelValue,
  (next) => {
    if (next !== text.value) text.value = next
  },
)

function clearTimer() {
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
}

function onInput(event: Event) {
  text.value = (event.target as HTMLInputElement).value
  clearTimer()
  timer = setTimeout(() => emit('update:modelValue', text.value), props.delay)
}

function onSubmit() {
  clearTimer()
  emit('update:modelValue', text.value)
  emit('submit', text.value)
}

function reset() {
  text.value = ''
  clearTimer()
  emit('update:modelValue', '')
  emit('submit', '')
}

/**
 * 把「还在去抖窗口里」的输入立刻同步给父组件，并返回当前值。
 *
 * 页面上的「检索 / 筛选」按钮必须先用它取值：用户打完字马上点按钮时，
 * 去抖定时器还没到点，父组件的 model 仍是旧值（常常是空串），
 * 按钮就成了「点了没反应」。回车路径本来就走 onSubmit，不受影响。
 */
function flush(): string {
  clearTimer()
  if (props.modelValue !== text.value) emit('update:modelValue', text.value)
  return text.value
}

defineExpose({ flush })

onBeforeUnmount(clearTimer)

const bind = () => ({
  ...Object.fromEntries(Object.entries(attrs).filter(([key]) => !['class', 'style'].includes(key))),
  ...controlA11yAttrs(field, { id: attrs.id as string | undefined }),
})
</script>

<template>
  <span class="lsearch">
    <input
      v-bind="bind()"
      class="lsearch__input"
      type="search"
      :value="text"
      :aria-label="label"
      :placeholder="placeholder"
      :disabled="disabled"
      @input="onInput"
      @keydown.enter.prevent="onSubmit"
    />
    <button
      v-if="text"
      type="button"
      class="lsearch__clear"
      aria-label="清除搜索"
      @click="reset"
    >
      ×
    </button>
  </span>
</template>

<style scoped>
.lsearch {
  position: relative;
  display: inline-flex;
  align-items: center;
  width: 100%;
}

.lsearch__input {
  width: 100%;
  height: var(--h-ctl);
  padding: 0 var(--sp-7) 0 var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--fs-sm);
}

.lsearch__input:focus {
  outline: none;
  border-color: var(--c-accent);
}

.lsearch__input::-webkit-search-cancel-button {
  appearance: none;
}

.lsearch__clear {
  position: absolute;
  right: var(--sp-2);
  width: 20px;
  height: 20px;
  border-radius: var(--r-1);
  color: var(--c-text-mute);
  font-size: var(--fs-md);
  line-height: 1;
}

.lsearch__clear:hover {
  background: var(--c-surface-2);
  color: var(--c-text);
}

.lsearch__clear:active {
  background: var(--c-surface-3);
}
</style>
