<script setup lang="ts">
withDefaults(
  defineProps<{
    label: string
    value: string | number
    unit?: string
    hint?: string
    tone?: 'neutral' | 'accent' | 'warn' | 'danger'
  }>(),
  { unit: '', hint: '', tone: 'neutral' },
)
</script>

<template>
  <div class="lstat" :class="`lstat--${tone}`">
    <span class="lstat__label">{{ label }}</span>
    <p class="lstat__value">
      <span class="lstat__num">{{ value }}</span>
      <span v-if="unit" class="lstat__unit">{{ unit }}</span>
    </p>
    <p v-if="hint" class="lstat__hint">{{ hint }}</p>
  </div>
</template>

<style scoped>
.lstat {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--sp-5) var(--sp-6);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  min-width: 0;
}

.lstat--accent {
  background-image: var(--grad-panel);
}

.lstat--warn {
  border-color: var(--c-warn-border);
}

.lstat--danger {
  border-color: var(--c-danger-border);
}

.lstat__label {
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lstat__value {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
  line-height: var(--lh-tight);
}

.lstat__num {
  font-family: var(--f-display);
  font-size: 30px;
  font-weight: 400;
  font-variant-numeric: tabular-nums;
  color: var(--c-text);
  letter-spacing: var(--ls-display);
  text-align: right;
}

.lstat__unit {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.lstat__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}
</style>
