<script setup lang="ts">
withDefaults(
  defineProps<{
    tone?: 'neutral' | 'accent' | 'ok' | 'warn' | 'danger'
    mono?: boolean
    dense?: boolean
  }>(),
  { tone: 'neutral', mono: false, dense: false },
)
</script>

<template>
  <span class="ltag" :class="[`ltag--${tone}`, { 'is-mono': mono, 'is-dense': dense }]">
    <slot />
  </span>
</template>

<style scoped>
.ltag {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-pill);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
  font-weight: 500;
  line-height: 1;
  color: var(--c-text-dim);
  white-space: nowrap;
}

.ltag.is-dense {
  height: 18px;
  padding: 0 6px;
  font-size: var(--fs-micro);
}

.ltag--accent {
  border-color: var(--c-accent-border);
  background: var(--c-accent-wash);
  color: var(--c-accent);
}

.ltag--ok {
  border-color: var(--c-ok-border);
  background: var(--c-ok-wash);
  color: var(--c-ok);
}

.ltag--warn {
  border-color: var(--c-warn-border);
  background: var(--c-warn-wash);
  color: var(--c-warn);
}

.ltag--danger {
  border-color: var(--c-danger-border);
  background: var(--c-danger-wash);
  color: var(--c-danger);
}
</style>
