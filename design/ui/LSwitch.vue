<script setup lang="ts">
import { SwitchRoot, SwitchThumb } from 'reka-ui'

withDefaults(
  defineProps<{ modelValue?: boolean; disabled?: boolean; label?: string }>(),
  { modelValue: false, disabled: false, label: '' },
)

const emit = defineEmits<{ 'update:modelValue': [boolean] }>()
</script>

<template>
  <label class="lswitch">
    <SwitchRoot
      :model-value="modelValue"
      :disabled="disabled"
      class="lswitch__root"
      @update:model-value="(v) => emit('update:modelValue', Boolean(v))"
    >
      <SwitchThumb class="lswitch__thumb" />
    </SwitchRoot>
    <span v-if="label || $slots.default" class="lswitch__label"><slot>{{ label }}</slot></span>
  </label>
</template>

<style scoped>
.lswitch {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
  cursor: pointer;
}

.lswitch__root {
  position: relative;
  width: 34px;
  height: 20px;
  flex: none;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-pill);
  background: var(--c-surface-3);
  transition: background var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease);
}

.lswitch__root[data-state='checked'] {
  background: var(--c-accent);
  border-color: var(--c-accent);
}

.lswitch__root[disabled] {
  opacity: 0.45;
}

.lswitch__thumb {
  display: block;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
  transform: translateX(2px);
  margin-top: 2px;
  transition: transform var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
}

.lswitch__root[data-state='checked'] .lswitch__thumb {
  background: var(--c-surface);
  transform: translateX(16px);
}

.lswitch__label {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}
</style>
