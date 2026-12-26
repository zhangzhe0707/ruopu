<script setup lang="ts">
import { dismissToast, useToasts } from '@design/lib/toast'

const state = useToasts()
</script>

<template>
  <div class="ltoaster" role="status" aria-live="polite">
    <TransitionGroup name="ltoast">
      <button
        v-for="item in state.items"
        :key="item.id"
        type="button"
        class="ltoast"
        :class="`ltoast--${item.tone}`"
        @click="dismissToast(item.id)"
      >
        <span class="ltoast__bar" aria-hidden="true" />
        <span class="ltoast__text">{{ item.text }}</span>
      </button>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.ltoaster {
  position: fixed;
  right: var(--sp-6);
  bottom: var(--sp-6);
  z-index: var(--z-toast);
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  max-width: 380px;
}

.ltoast {
  display: flex;
  align-items: stretch;
  gap: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  text-align: left;
  color: var(--c-text-dim);
  font-size: var(--fs-sm);
  line-height: var(--lh-snug);
}

.ltoast__bar {
  flex: none;
  width: 2px;
  background: var(--c-accent);
}

.ltoast--ok .ltoast__bar {
  background: var(--c-ok);
}

.ltoast--danger .ltoast__bar {
  background: var(--c-danger);
}

.ltoast__text {
  flex: 1 1 auto;
  word-break: break-word;
}

.ltoast-enter-active,
.ltoast-leave-active {
  transition: opacity var(--dur) var(--ease), transform var(--dur) var(--ease);
}

.ltoast-enter-from,
.ltoast-leave-to {
  opacity: 0;
  transform: translateY(4px);
}
</style>
