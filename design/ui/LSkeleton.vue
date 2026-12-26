<script setup lang="ts">
withDefaults(
  defineProps<{ rows?: number; height?: number; width?: string }>(),
  { rows: 3, height: 10, width: '100%' },
)
</script>

<template>
  <div class="lskel" aria-busy="true" aria-live="polite">
    <span
      v-for="i in rows"
      :key="i"
      class="lskel__bar"
      :style="{ height: `${height}px`, width: i === rows ? '62%' : width }"
    />
  </div>
</template>

<style scoped>
.lskel {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.lskel__bar {
  display: block;
  background: var(--c-surface-2);
  border-radius: var(--r-1);
  animation: lskel-pulse var(--dur-loop) var(--ease-loop) infinite;
}

@keyframes lskel-pulse {
  0%,
  100% {
    opacity: 0.55;
  }
  50% {
    opacity: 1;
  }
}
</style>
