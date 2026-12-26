<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    value: number
    max?: number
    tone?: 'accent' | 'ok' | 'warn' | 'danger'
    showValue?: boolean
    height?: number
  }>(),
  { max: 100, tone: 'accent', showValue: false, height: 4 },
)

const pct = computed(() => {
  const raw = props.max > 0 ? (props.value / props.max) * 100 : 0
  return Math.max(0, Math.min(100, Number.isFinite(raw) ? raw : 0))
})
</script>

<template>
  <div class="lprog">
    <div class="lprog__track" :style="{ height: `${height}px` }">
      <div class="lprog__fill" :class="`lprog__fill--${tone}`" :style="{ width: `${pct}%` }" />
    </div>
    <span v-if="showValue" class="lprog__value">{{ pct.toFixed(0) }}%</span>
  </div>
</template>

<style scoped>
.lprog {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  width: 100%;
}

.lprog__track {
  flex: 1 1 auto;
  background: var(--c-surface-3);
  border-radius: var(--r-1);
  overflow: hidden;
}

.lprog__fill {
  height: 100%;
  background: var(--c-accent);
  transition: width var(--dur) var(--ease);
}

.lprog__fill--ok {
  background: var(--c-ok);
}

.lprog__fill--warn {
  background: var(--c-warn);
}

.lprog__fill--danger {
  background: var(--c-danger);
}

.lprog__value {
  flex: none;
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  min-width: 32px;
  text-align: right;
}
</style>
