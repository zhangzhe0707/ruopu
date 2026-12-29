<script setup lang="ts">
withDefaults(
  defineProps<{
    variant?: 'solid' | 'outline' | 'ghost' | 'plain' | 'danger'
    size?: 'sm' | 'md' | 'lg'
    disabled?: boolean
    loading?: boolean
    block?: boolean
    type?: 'button' | 'submit' | 'reset'
  }>(),
  { variant: 'outline', size: 'md', disabled: false, loading: false, block: false, type: 'button' },
)
</script>

<template>
  <button
    :type="type"
    class="lbtn"
    :class="[`lbtn--${variant}`, `lbtn--${size}`, { 'lbtn--block': block, 'is-loading': loading }]"
    :disabled="disabled || loading"
    :aria-busy="loading ? 'true' : undefined"
  >
    <span v-if="loading" class="lbtn__spin" aria-hidden="true" />
    <slot />
  </button>
</template>

<style scoped>
.lbtn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
  height: var(--h-ctl);
  padding: 0 var(--sp-5);
  border-radius: var(--r-1);
  border: 1px solid var(--c-line-strong);
  background: transparent;
  color: var(--c-text);
  font-size: var(--fs-sm);
  font-weight: 500;
  line-height: 1;
  letter-spacing: var(--ls-tight);
  white-space: nowrap;
  transition: background var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease),
    color var(--dur-fast) var(--ease);
}

.lbtn--sm {
  height: var(--h-ctl-sm);
  padding: 0 var(--sp-4);
  font-size: var(--fs-meta);
}

.lbtn--lg {
  height: var(--h-ctl-lg);
  padding: 0 var(--sp-6);
  font-size: var(--fs-body);
}

.lbtn--block {
  width: 100%;
}

.lbtn--solid {
  background: var(--c-action);
  border-color: var(--c-action);
  color: var(--c-text-invert);
  font-weight: 500;
}

.lbtn--solid:hover:not(:disabled) {
  background: var(--c-action-hover);
  border-color: var(--c-action-hover);
}

.lbtn--solid:active:not(:disabled) {
  background: var(--c-action-press);
}

.lbtn--outline {
  background: var(--c-surface);
  border-color: var(--c-accent);
  color: var(--c-accent);
}

.lbtn--outline:hover:not(:disabled) {
  background: var(--c-accent-wash);
  border-color: var(--c-accent-hover);
  color: var(--c-accent-hover);
}

.lbtn--outline:active:not(:disabled) {
  background: var(--c-accent-wash-2);
}

.lbtn--ghost {
  border-color: transparent;
  color: var(--c-text-dim);
}

.lbtn--ghost:hover:not(:disabled) {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.lbtn--plain {
  border-color: transparent;
  color: var(--c-text-mute);
  padding: 0 var(--sp-3);
}

.lbtn--plain:hover:not(:disabled) {
  color: var(--c-accent);
}

.lbtn--danger {
  border-color: var(--c-danger);
  color: var(--c-danger);
}

.lbtn--danger:hover:not(:disabled) {
  background: var(--c-danger-wash);
}

.lbtn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}

.lbtn__spin {
  width: 9px;
  height: 9px;
  border: 1px solid currentColor;
  border-top-color: transparent;
  border-radius: 50%;
  animation: lbtn-spin var(--dur-spin) linear infinite;
}

@keyframes lbtn-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
