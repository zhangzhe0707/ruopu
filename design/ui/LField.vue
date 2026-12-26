<script setup lang="ts">
import { computed, provide } from 'vue'
import { FIELD_A11Y, nextFieldId, type FieldA11y } from '@design/lib/a11y'

const props = withDefaults(
  defineProps<{
    label?: string
    hint?: string
    error?: string
    required?: boolean
    inline?: boolean
    /**
     * 字段名：与表单校验的键一一对应，渲染成 `data-field`。
     * 校验失败时 `focusField(name)` 靠它在对话框里找到第一个非法控件。
     */
    name?: string
  }>(),
  { label: '', hint: '', error: '', required: false, inline: false, name: '' },
)

/**
 * 标签、提示、错误三处文本在 DOM 上都是输入框的**兄弟节点**，不建立关联的话
 * 读屏软件读到的只是一个没有名字的编辑框，校验失败也听不到原因。
 * 这里生成 id 并把上下文下发给真正的控件（见 design/lib/a11y.ts）。
 */
const uid = nextFieldId()
const controlId = `${uid}-control`
const labelId = `${uid}-label`
const descId = `${uid}-desc`

const hasDesc = computed(() => Boolean(props.error || props.hint))

provide<FieldA11y>(FIELD_A11Y, {
  controlId,
  labelId,
  get describedById() {
    return hasDesc.value ? descId : undefined
  },
  get invalid() {
    return Boolean(props.error)
  },
  get required() {
    return props.required
  },
})
</script>

<template>
  <div class="lfield" :class="{ 'lfield--inline': inline }" :data-field="name || undefined">
    <div v-if="label || $slots.label" class="lfield__head">
      <span :id="labelId" class="lfield__label">
        <slot name="label">{{ label }}</slot>
        <span v-if="required" class="lfield__req" aria-hidden="true">*</span>
        <span v-if="required" class="lfield__sr">（必填）</span>
      </span>
      <span v-if="$slots.aside" class="lfield__aside"><slot name="aside" /></span>
    </div>
    <div class="lfield__control"><slot /></div>
    <!-- 错误出现即播报：role="alert" 让读屏软件在字段校验失败时主动读出原因 -->
    <p v-if="error" :id="descId" class="lfield__error" role="alert">{{ error }}</p>
    <p v-else-if="hint" :id="descId" class="lfield__hint">{{ hint }}</p>
  </div>
</template>

<style scoped>
.lfield {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
}

.lfield--inline {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-5);
}

.lfield__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-4);
}

.lfield__label {
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-dim);
}

.lfield__req {
  color: var(--c-accent);
  margin-left: 2px;
}

/* 视觉隐藏但可被读屏软件读取：把「必填」从符号变成语言 */
.lfield__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}

.lfield__aside {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.lfield__control {
  min-width: 0;
}

.lfield__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.lfield__error {
  font-size: var(--fs-meta);
  color: var(--c-danger);
  line-height: var(--lh-snug);
}
</style>
