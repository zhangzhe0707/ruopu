<script setup lang="ts">
/**
 * 可搜索下拉：模型选择、成员选择、知识库选择。
 *
 * 本地模糊过滤（label 与 note 都参与），也允许把关键词抛给后端做受控远程
 * 搜索。不做多选——多选用 `LTagInput` 或表格勾选，把两种交互塞进同一个
 * 构件，键盘与读屏语义就会互相打架（combobox 只能表达单一值）。
 */
import { computed, nextTick, ref, useAttrs } from 'vue'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'
import type { ComboOption } from '@design/lib/combo'

defineOptions({ inheritAttrs: false })

const props = withDefaults(
  defineProps<{
    modelValue?: string
    options: ComboOption[]
    label: string
    placeholder?: string
    emptyText?: string
    disabled?: boolean
    /** 远程搜索：输入后抛关键词，由调用方更新 options */
    remote?: boolean
  }>(),
  { modelValue: '', placeholder: '搜索或选择', emptyText: '没有匹配项', disabled: false, remote: false },
)

const emit = defineEmits<{ 'update:modelValue': [string]; search: [string] }>()

const attrs = useAttrs()
const field = useFieldA11y()
const open = ref(false)
const keyword = ref('')
const active = ref(0)
const listId = `lcombo-${Math.random().toString(36).slice(2, 8)}`

const selected = computed(() => props.options.find((option) => option.value === props.modelValue))

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return props.options
  return props.options.filter(
    (option) =>
      option.label.toLowerCase().includes(text) || (option.note || '').toLowerCase().includes(text),
  )
})

const bind = computed(() => ({
  ...Object.fromEntries(Object.entries(attrs).filter(([key]) => !['class', 'style'].includes(key))),
  ...controlA11yAttrs(field, { id: attrs.id as string | undefined }),
}))

function onInput(event: Event) {
  keyword.value = (event.target as HTMLInputElement).value
  open.value = true
  active.value = 0
  if (props.remote) emit('search', keyword.value)
}

async function pick(option: ComboOption) {
  emit('update:modelValue', option.value)
  keyword.value = ''
  open.value = false
  await nextTick()
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    open.value = true
    active.value = Math.min(active.value + 1, filtered.value.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    active.value = Math.max(active.value - 1, 0)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const option = filtered.value[active.value]
    if (option) void pick(option)
  } else if (event.key === 'Escape') {
    open.value = false
  }
}
</script>

<template>
  <div class="lcombo">
    <input
      v-bind="bind"
      class="lcombo__input"
      type="text"
      role="combobox"
      :aria-label="label"
      :aria-expanded="open ? 'true' : 'false'"
      :aria-controls="listId"
      :aria-autocomplete="'list'"
      :aria-activedescendant="open && filtered[active] ? `${listId}-${active}` : undefined"
      :value="open ? keyword : selected?.label || ''"
      :placeholder="selected ? selected.label : placeholder"
      :disabled="disabled"
      autocomplete="off"
      @focus="open = true"
      @input="onInput"
      @keydown="onKeydown"
      @blur="open = false"
    />
    <span class="lcombo__chevron" aria-hidden="true">▾</span>
    <!--
      这个下拉是自己用 v-if 控制的，所以能做真正的成对进出场：
      入场 180ms / 退场 140ms，退场比入场短——离开不该比出现更久。
    -->
    <Transition name="lcombo">
      <ul v-if="open" :id="listId" class="lcombo__list" role="listbox" :aria-label="label">
      <li
        v-for="(option, index) in filtered"
        :id="`${listId}-${index}`"
        :key="option.value"
        class="lcombo__opt"
        :class="{ 'is-active': index === active, 'is-selected': option.value === modelValue }"
        role="option"
        :aria-selected="option.value === modelValue"
        @mousedown.prevent="pick(option)"
        @mouseenter="active = index"
      >
        <span class="lcombo__label">{{ option.label }}</span>
        <span v-if="option.note" class="lcombo__note">{{ option.note }}</span>
      </li>
        <li v-if="!filtered.length" class="lcombo__empty">{{ emptyText }}</li>
      </ul>
    </Transition>
  </div>
</template>

<style scoped>
.lcombo {
  position: relative;
  width: 100%;
}

.lcombo__input {
  width: 100%;
  height: var(--h-ctl);
  padding: 0 var(--sp-7) 0 var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--fs-sm);
}

.lcombo__input:focus {
  outline: none;
  border-color: var(--c-accent);
}

.lcombo__chevron {
  position: absolute;
  right: var(--sp-3);
  top: 50%;
  transform: translateY(-50%);
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
  pointer-events: none;
}

.lcombo__list {
  position: absolute;
  z-index: var(--z-popover);
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  max-height: 260px;
  overflow: auto;
  padding: var(--sp-1);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
}

.lcombo-enter-active {
  transition:
    opacity var(--dur-2) var(--ease-out),
    transform var(--dur-2) var(--ease-out);
}

.lcombo-leave-active {
  transition:
    opacity var(--dur-exit) var(--ease-in),
    transform var(--dur-exit) var(--ease-in);
}

.lcombo-enter-from,
.lcombo-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

.lcombo__opt {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border-radius: var(--r-1);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  cursor: pointer;
}

.lcombo__opt.is-active {
  background: var(--c-surface-2);
}

.lcombo__opt.is-selected {
  color: var(--c-text);
  border-left: 2px solid var(--c-accent);
}

.lcombo__note {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.lcombo__empty {
  padding: var(--sp-3);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}
</style>
