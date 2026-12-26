<script setup lang="ts">
import { computed, useAttrs } from 'vue'
import {
  SelectContent,
  SelectIcon,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectPortal,
  SelectRoot,
  SelectTrigger,
  SelectViewport,
} from 'reka-ui'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

export interface LSelectOption {
  label: string
  value: string
  hint?: string
  disabled?: boolean
}

const props = withDefaults(
  defineProps<{
    modelValue?: string
    options: LSelectOption[]
    placeholder?: string
    size?: 'sm' | 'md'
    disabled?: boolean
    invalid?: boolean
  }>(),
  { modelValue: '', placeholder: '请选择', size: 'md', disabled: false, invalid: false },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()

/**
 * 触发器是一个 role="combobox" 的 button，可访问名默认只来自当前选中值——
 * 读屏软件会说「已选择 xxx」，但不会说这个字段叫什么。所以把 LField 的
 * 标签与提示一并挂上去。
 *
 * 根节点 `SelectRoot` 不渲染 DOM，属性透传没有落点，因此关闭默认透传并把
 * 除 class/style 外的属性显式绑到触发器上（`aria-label` 这类用法才生效）。
 */
defineOptions({ inheritAttrs: false })

const attrs = useAttrs()
const field = useFieldA11y()
/**
 * 选中项的文字由调用方传入的 options 决定，不再依赖 reka 的 SelectValue：
 * 后者从**已挂载的 option 元素**反查标签，而选项只在展开时才挂载，于是关闭状态
 * 下即使是「已选：主模型」也一直显示占位符「请选择」——表单回填、详情页只读
 * 展示都会被这句话覆盖（本仓 14 处调用都受影响）。
 */
const selectedLabel = computed(
  () => props.options.find((option) => option.value === props.modelValue)?.label ?? '',
)
const triggerFallthrough = computed(() => {
  const { class: _class, style: _style, ...rest } = attrs
  return rest
})
const triggerAttrs = computed(() =>
  controlA11yAttrs(field, { id: attrs.id as string | undefined, invalid: props.invalid }),
)
// 模板里同一元素只能有一个 v-bind，合并后一次绑定。
const boundAttrs = computed(() => ({ ...triggerFallthrough.value, ...triggerAttrs.value }))
</script>

<template>
  <SelectRoot
    :model-value="modelValue"
    :disabled="disabled"
    @update:model-value="(value) => emit('update:modelValue', String(value ?? ''))"
  >
    <SelectTrigger
      v-bind="boundAttrs"
      class="lselect__trigger"
      :class="[`lselect__trigger--${size}`, { 'is-invalid': invalid }, attrs.class]"
    >
      <span class="lselect__value" :class="{ 'is-placeholder': !selectedLabel }">
        {{ selectedLabel || placeholder }}
      </span>
      <SelectIcon class="lselect__chevron">▾</SelectIcon>
    </SelectTrigger>
    <SelectPortal>
      <SelectContent class="lselect__content" position="popper" :side-offset="3">
        <SelectViewport class="lselect__viewport">
          <SelectItem
            v-for="option in options"
            :key="option.value"
            :value="option.value"
            :disabled="option.disabled"
            class="lselect__item"
          >
            <span class="lselect__label">{{ option.label }}</span>
            <span v-if="option.hint" class="lselect__hint">{{ option.hint }}</span>
            <SelectItemIndicator class="lselect__mark">✓</SelectItemIndicator>
          </SelectItem>
        </SelectViewport>
      </SelectContent>
    </SelectPortal>
  </SelectRoot>
</template>

<style scoped>
.lselect__trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  width: 100%;
  height: var(--h-ctl);
  padding: 0 var(--sp-4);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
  color: var(--c-text);
  font-size: var(--fs-sm);
  text-align: left;
  transition: border-color var(--dur-fast) var(--ease), box-shadow var(--dur-fast) var(--ease);
}

.lselect__trigger--sm {
  height: var(--h-ctl-sm);
  font-size: var(--fs-meta);
}

.lselect__trigger.is-invalid {
  border-color: var(--c-danger);
}

.lselect__trigger[data-state='open'],
.lselect__trigger:focus-visible {
  border-color: var(--c-accent);
  box-shadow: 0 0 0 3px var(--c-accent-wash);
  outline: none;
}

.lselect__value {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lselect__value.is-placeholder {
  color: var(--c-text-mute);
}

.lselect__chevron {
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
}
</style>

<!--
  下拉弹层走 Teleport，SelectContent/SelectViewport/SelectItem 都是组件根节点，
  Vue 作用域属性传不到（实测节点上没有 data-v-xxx），scoped 规则不命中。
  因此这一段必须全局，靠 .lselect__ 前缀隔离。
-->
<style>

.lselect__content {
  z-index: var(--z-popover);
  min-width: var(--reka-select-trigger-width, 160px);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-3);
  overflow: hidden;
}

.lselect__content[data-state='open'] {
  animation: lselect-in var(--dur-2) var(--ease-out);
}

@keyframes lselect-in {
  from {
    opacity: 0;
    scale: 0.97;
  }
}

.lselect__viewport {
  padding: var(--sp-1);
  max-height: 260px;
  overflow: auto;
}

.lselect__item {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  height: var(--h-row);
  padding: 0 var(--sp-4);
  border-radius: var(--r-1);
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
  cursor: pointer;
  user-select: none;
}

.lselect__item[data-highlighted] {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.lselect__item[data-disabled] {
  opacity: 0.4;
  cursor: not-allowed;
}

.lselect__label {
  flex: 1 1 auto;
}

.lselect__hint {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.lselect__mark {
  color: var(--c-accent);
  font-size: var(--fs-meta);
}
</style>
