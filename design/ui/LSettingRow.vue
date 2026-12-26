<script setup lang="ts">
/**
 * 设置行：九张配置页里「标签 + 说明 + 控件」的手工拼装统一到这里。
 *
 * 窄屏（< 900px）标签与控件改为上下排——配置页在笔记本分屏下最容易挤成一团；
 * 宽屏左右两栏、控件右对齐，扫描一列标签比来回找控件快。
 * 只做布局：校验与错误文案仍归 `LField`。
 */
import { provide } from 'vue'
import { nextFieldId, FIELD_A11Y, type FieldA11y } from '@design/lib/a11y'

const props = withDefaults(
  defineProps<{
    label: string
    desc?: string
    required?: boolean
    align?: 'start' | 'center'
    invalid?: boolean
    error?: string
  }>(),
  { desc: '', required: false, align: 'start', invalid: false, error: '' },
)

const ids = {
  control: nextFieldId('lsr'),
  label: nextFieldId('lsr-label'),
  desc: nextFieldId('lsr-desc'),
}

/**
 * 与 `LField` 同一套契据：把控件 id、标签 id 与错误描述下发，
 * 子控件（LInput/LSelect/LNumberInput…）自己挂 aria-*。
 */
/**
 * 用 getter 而不是快照：`invalid` 会随提交校验变化，快照会让读屏软件
 * 一直听到挂载那一刻的状态。
 */
provide<FieldA11y>(FIELD_A11Y, {
  get controlId() {
    return ids.control
  },
  get labelId() {
    return ids.label
  },
  get describedById() {
    return props.error || props.desc ? ids.desc : undefined
  },
  get invalid() {
    return props.invalid || Boolean(props.error)
  },
  get required() {
    return props.required
  },
})
</script>

<template>
  <div class="lsetrow" :class="[`lsetrow--${align}`, { 'is-invalid': invalid || error }]">
    <div class="lsetrow__meta">
      <span :id="ids.label" class="lsetrow__label">
        {{ label }}
        <em v-if="required" class="lsetrow__req" aria-hidden="true">*</em>
        <span v-if="required" class="lsetrow__sr">必填</span>
      </span>
      <p v-if="desc || error" :id="ids.desc" class="lsetrow__desc" :class="{ 'is-error': error }">
        {{ error || desc }}
      </p>
    </div>
    <div class="lsetrow__control">
      <slot />
    </div>
    <div v-if="$slots.extra" class="lsetrow__extra">
      <slot name="extra" />
    </div>
  </div>
</template>

<style scoped>
.lsetrow {
  display: grid;
  grid-template-columns: minmax(160px, 240px) minmax(0, 1fr) auto;
  align-items: start;
  gap: var(--sp-4);
  padding: var(--sp-3) 0;
  border-bottom: 1px solid var(--c-line);
}

.lsetrow:last-child {
  border-bottom: 0;
}

.lsetrow--center {
  align-items: center;
}

.lsetrow__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lsetrow__label {
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--c-text);
}

.lsetrow__req {
  color: var(--c-danger);
  font-style: normal;
  margin-left: 2px;
}

.lsetrow__desc {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.lsetrow__desc.is-error {
  color: var(--c-danger);
}

.lsetrow__control {
  justify-self: end;
  width: min(360px, 100%);
}

.lsetrow__extra {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.lsetrow__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

@media (max-width: 900px) {
  .lsetrow {
    grid-template-columns: minmax(0, 1fr);
    gap: var(--sp-2);
  }

  .lsetrow__control {
    justify-self: stretch;
    width: 100%;
  }
}
</style>
