<script setup lang="ts">
withDefaults(defineProps<{ size?: number; label?: string }>(), { size: 12, label: '' })
</script>

<template>
  <span class="lspin" role="status" :aria-label="label || '加载中'">
    <span class="lspin__ring" :style="{ width: `${size}px`, height: `${size}px` }" aria-hidden="true" />
    <span v-if="label" class="lspin__label">{{ label }}</span>
  </span>
</template>

<style scoped>
.lspin {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
}

.lspin__ring {
  display: block;
  border: 1px solid var(--c-line-strong);
  border-top-color: var(--c-accent);
  border-radius: 50%;
  animation: lspin-rotate var(--dur-spin) linear infinite;
}

.lspin__label {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

@keyframes lspin-rotate {
  to {
    transform: rotate(360deg);
  }
}
</style>
