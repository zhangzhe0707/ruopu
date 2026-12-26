<script setup lang="ts">
import { CheckboxIndicator, CheckboxRoot } from 'reka-ui'

withDefaults(
  defineProps<{ modelValue?: boolean; disabled?: boolean; label?: string }>(),
  { modelValue: false, disabled: false, label: '' },
)

const emit = defineEmits<{ 'update:modelValue': [boolean] }>()
</script>

<template>
  <label class="lcheck">
    <CheckboxRoot
      :model-value="modelValue"
      :disabled="disabled"
      class="lcheck__box"
      @update:model-value="(v) => emit('update:modelValue', Boolean(v))"
    >
      <CheckboxIndicator class="lcheck__mark">✓</CheckboxIndicator>
    </CheckboxRoot>
    <span v-if="label || $slots.default" class="lcheck__label"><slot>{{ label }}</slot></span>
  </label>
</template>

<style scoped>
.lcheck {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
  cursor: pointer;
}

.lcheck__box {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 13px;
  height: 13px;
  flex: none;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-sunken);
}

.lcheck__box[data-state='checked'] {
  border-color: var(--c-accent);
  background: var(--c-accent-wash);
}

.lcheck__box[disabled] {
  opacity: 0.45;
}

.lcheck__mark {
  font-size: 9px;
  line-height: 1;
  color: var(--c-accent);
}

.lcheck__label {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}
</style>
