<script setup lang="ts">
/**
 * 词条输入：标签、白名单、变量名、事件订阅主题。
 *
 * 回车或逗号成词，退格删末项，重复与超限拒绝并给出原因——「静默丢弃」
 * 是这类构件最常见的坑：用户以为加上了，实际没加。
 * 不做远程建议，那属于 `LComboBox`；两者混在一起会把焦点管理搞乱。
 */
import { computed, ref, useAttrs } from 'vue'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

defineOptions({ inheritAttrs: false })

const props = withDefaults(
  defineProps<{
    modelValue?: string[]
    max?: number
    placeholder?: string
    pattern?: RegExp
    label: string
    disabled?: boolean
    /** 校验失败时的自定义提示（如环境变量名规则） */
    rejectText?: string
  }>(),
  { modelValue: () => [], placeholder: '输入后回车', label: '词条', disabled: false, rejectText: '' },
)

const emit = defineEmits<{ 'update:modelValue': [string[]] }>()

const attrs = useAttrs()
const field = useFieldA11y()
const draft = ref('')
const notice = ref('')

const full = computed(() => props.max !== undefined && props.modelValue.length >= props.max)
const bind = computed(() => ({
  ...Object.fromEntries(Object.entries(attrs).filter(([key]) => !['class', 'style'].includes(key))),
  ...controlA11yAttrs(field),
}))

function commit() {
  const value = draft.value.trim().replace(/,$/, '').trim()
  if (!value) return
  if (props.pattern && !props.pattern.test(value)) {
    notice.value = props.rejectText || '格式不符合要求'
    return
  }
  if (props.modelValue.includes(value)) {
    notice.value = `「${value}」已存在`
    draft.value = ''
    return
  }
  if (full.value) {
    notice.value = `最多 ${props.max} 项`
    return
  }
  notice.value = ''
  draft.value = ''
  emit('update:modelValue', [...props.modelValue, value])
}

function remove(index: number) {
  const next = props.modelValue.filter((_, i) => i !== index)
  notice.value = ''
  emit('update:modelValue', next)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' || event.key === ',') {
    event.preventDefault()
    commit()
  } else if (event.key === 'Backspace' && !draft.value && props.modelValue.length) {
    remove(props.modelValue.length - 1)
  }
}
</script>

<template>
  <div class="ltaginput" :class="{ 'is-disabled': disabled }">
    <span
      v-for="(tag, index) in modelValue"
      :key="`${tag}-${index}`"
      class="ltaginput__tag"
    >
      {{ tag }}
      <button
        type="button"
        class="ltaginput__x"
        :aria-label="`移除 ${tag}`"
        :disabled="disabled"
        @click="remove(index)"
      >
        ×
      </button>
    </span>
    <input
      v-bind="bind"
      class="ltaginput__input"
      :value="draft"
      :aria-label="label"
      :placeholder="full ? `已达上限 ${max} 项` : placeholder"
      :disabled="disabled || full"
      @input="draft = ($event.target as HTMLInputElement).value"
      @keydown="onKeydown"
      @blur="commit"
    />
  </div>
  <p v-if="notice" class="ltaginput__notice" role="alert">{{ notice }}</p>
</template>

<style scoped>
.ltaginput {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-2);
  min-height: var(--h-ctl);
  padding: var(--sp-1) var(--sp-2);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
}

.ltaginput:focus-within {
  border-color: var(--c-accent);
}

.ltaginput.is-disabled {
  background: var(--c-surface-2);
}

.ltaginput__tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 4px 0 6px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-pill);
  background: var(--c-surface-2);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-dim);
}

.ltaginput__x {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
  line-height: 1;
}

.ltaginput__x:hover {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.ltaginput__x:active {
  background: var(--c-line);
}

.ltaginput__input {
  flex: 1;
  min-width: 100px;
  height: 22px;
  border: 0;
  background: transparent;
  color: var(--c-text);
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
}

.ltaginput__input:focus {
  outline: none;
}

.ltaginput__notice {
  margin-top: var(--sp-1);
  font-size: var(--fs-meta);
  color: var(--c-warn);
}
</style>
