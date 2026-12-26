<script setup lang="ts">
import { RadioGroupIndicator, RadioGroupItem, RadioGroupRoot } from 'reka-ui'

withDefaults(
  defineProps<{
    modelValue?: string
    options: { label: string; value: string; hint?: string }[]
    disabled?: boolean
    direction?: 'row' | 'column'
  }>(),
  { modelValue: '', disabled: false, direction: 'row' },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()
</script>

<template>
  <RadioGroupRoot
    :model-value="modelValue"
    :disabled="disabled"
    class="lradio"
    :class="`lradio--${direction}`"
    @update:model-value="(v) => emit('update:modelValue', String(v ?? ''))"
  >
    <label v-for="option in options" :key="option.value" class="lradio__item">
      <RadioGroupItem :value="option.value" class="lradio__dot">
        <RadioGroupIndicator class="lradio__inner" />
      </RadioGroupItem>
      <span class="lradio__label">{{ option.label }}</span>
      <span v-if="option.hint" class="lradio__hint">{{ option.hint }}</span>
    </label>
  </RadioGroupRoot>
</template>

<style scoped>
.lradio {
  display: flex;
  gap: var(--sp-5);
}

.lradio--column {
  flex-direction: column;
  gap: var(--sp-3);
}

.lradio__item {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
  cursor: pointer;
}

.lradio__dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 12px;
  height: 12px;
  flex: none;
  border: 1px solid var(--c-line-strong);
  border-radius: 50%;
  background: var(--c-sunken);
}

.lradio__dot[data-state='checked'] {
  border-color: var(--c-accent);
}

.lradio__inner {
  display: block;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--c-accent);
}

.lradio__label {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.lradio__hint {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}
</style>
