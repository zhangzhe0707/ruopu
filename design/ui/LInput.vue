<script setup lang="ts">
import { computed, useAttrs } from 'vue'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

const props = withDefaults(
  defineProps<{
    modelValue?: string | number
    placeholder?: string
    type?: string
    size?: 'sm' | 'md' | 'lg'
    mono?: boolean
    disabled?: boolean
    invalid?: boolean
    autofocus?: boolean
  }>(),
  { modelValue: '', type: 'text', size: 'md', mono: false, disabled: false, invalid: false },
)

const emit = defineEmits<{ 'update:modelValue': [string]; enter: []; blur: [] }>()

/**
 * 外层 `<label>` 在没有文本时无法提供可访问名，所以真正的名字来自 `LField`
 * 下发的 `aria-labelledby`；`aria-describedby` 指向提示或错误文本。
 * 这些属性必须挂在 `<input>` 上——挂在包裹的 label 上读屏软件读不到。
 *
 * 因此关闭默认的属性透传（默认会落到根节点 label 上），把除 class/style 之外
 * 的属性显式转发给 input：`<LInput aria-label="搜索" />` 这类用法才能真正生效。
 */
defineOptions({ inheritAttrs: false })

const attrs = useAttrs()
const field = useFieldA11y()
const labelClass = computed(() => attrs.class)
const inputAttrs = computed(() => {
  const { class: _class, style: _style, ...rest } = attrs
  return rest
})
const controlAttrs = computed(() =>
  controlA11yAttrs(field, { id: attrs.id as string | undefined, invalid: props.invalid }),
)
// Vue 模板不允许同一个元素写两次 v-bind，先合并再绑一次。
const boundAttrs = computed(() => ({ ...inputAttrs.value, ...controlAttrs.value }))
</script>

<template>
  <label
    class="linput"
    :class="[`linput--${size}`, { 'is-invalid': invalid, 'is-disabled': disabled }, labelClass]"
  >
    <span v-if="$slots.prefix" class="linput__affix"><slot name="prefix" /></span>
    <input
      v-bind="boundAttrs"
      class="linput__field"
      :class="{ 'is-mono': mono }"
      :type="type"
      :value="modelValue"
      :placeholder="placeholder"
      :disabled="disabled"
      :autofocus="autofocus"
      @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
      @keydown.enter="emit('enter')"
      @blur="emit('blur')"
    />
    <span v-if="$slots.suffix" class="linput__affix"><slot name="suffix" /></span>
  </label>
</template>

<style scoped>
.linput {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  height: var(--h-ctl);
  padding: 0 var(--sp-4);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
  transition: border-color var(--dur-fast) var(--ease), box-shadow var(--dur-fast) var(--ease);
}

.linput--sm {
  height: var(--h-ctl-sm);
  padding: 0 var(--sp-3);
}

.linput--lg {
  height: var(--h-ctl-lg);
}

.linput:focus-within {
  border-color: var(--c-accent);
  box-shadow: 0 0 0 3px var(--c-accent-wash);
  outline: none;
}

.linput.is-invalid {
  border-color: var(--c-danger);
  box-shadow: 0 0 0 3px var(--c-danger-wash);
}

.linput.is-disabled {
  opacity: 0.5;
}

.linput__field {
  flex: 1 1 auto;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.linput__field::placeholder {
  color: var(--c-text-mute);
}

.linput__affix {
  display: inline-flex;
  align-items: center;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}
</style>
