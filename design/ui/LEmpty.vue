<script setup lang="ts">
withDefaults(
  defineProps<{ title?: string; hint?: string; compact?: boolean }>(),
  { title: '暂无内容', hint: '', compact: false },
)
</script>

<template>
  <div class="lempty" :class="{ 'is-compact': compact }">
    <span class="lempty__mark" aria-hidden="true">⌁</span>
    <p class="lempty__title">{{ title }}</p>
    <p v-if="hint" class="lempty__hint">{{ hint }}</p>
    <div v-if="$slots.default" class="lempty__action"><slot /></div>
  </div>
</template>

<style scoped>
.lempty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-2);
  padding: var(--sp-9) var(--sp-5);
  text-align: center;
}

.lempty.is-compact {
  padding: var(--sp-6) var(--sp-4);
}

.lempty__mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  margin-bottom: var(--sp-2);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface-2);
  color: var(--c-text-mute);
  font-family: var(--f-mono);
  font-size: var(--fs-lead);
  line-height: 1;
}

.lempty__title {
  font-size: var(--fs-body);
  font-weight: 500;
  color: var(--c-text);
}

.lempty__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  max-width: 34em;
  line-height: var(--lh-snug);
}

.lempty__action {
  margin-top: var(--sp-4);
}
</style>
