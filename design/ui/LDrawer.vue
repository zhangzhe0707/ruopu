<script setup lang="ts">
import {
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
} from 'reka-ui'

withDefaults(
  defineProps<{
    modelValue?: boolean
    title?: string
    description?: string
    width?: number
  }>(),
  { modelValue: false, title: '', description: '', width: 420 },
)

const emit = defineEmits<{ 'update:modelValue': [boolean] }>()
</script>

<template>
  <DialogRoot :open="modelValue" @update:open="(v: boolean) => emit('update:modelValue', v)">
    <DialogPortal>
      <DialogOverlay class="ldrawer__overlay" />
      <DialogContent class="ldrawer" :style="{ width: `${width}px` }">
        <header class="ldrawer__head">
          <div>
            <DialogTitle class="ldrawer__title">{{ title }}</DialogTitle>
            <DialogDescription v-if="description" class="ldrawer__desc">{{ description }}</DialogDescription>
          </div>
          <DialogClose class="ldrawer__close" aria-label="关闭">✕</DialogClose>
        </header>
        <div class="ldrawer__body"><slot /></div>
        <footer v-if="$slots.footer" class="ldrawer__foot"><slot name="footer" /></footer>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

<style scoped>
.ldrawer__overlay {
  position: fixed;
  inset: 0;
  z-index: var(--z-overlay);
  background: var(--c-scrim);
}

.ldrawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: calc(var(--z-overlay) + 1);
  display: flex;
  flex-direction: column;
  max-width: 96vw;
  border-left: 1px solid var(--c-line);
  background: var(--c-surface);
  box-shadow: var(--shadow-pop);
}

/*
 * 入场：遮罩 180ms 淡入，抽屉 320ms 从右侧推入（--dur-4 是唯一用在页面级的一档）。
 * 位移用 transform——抽屉本身没有别的 transform，不会和定位打架。
 */
.ldrawer__overlay[data-state='open'] {
  animation: ldrawer-fade var(--dur-2) var(--ease-out);
}

.ldrawer[data-state='open'] {
  animation: ldrawer-slide var(--dur-4) var(--ease-out);
}

@keyframes ldrawer-fade {
  from {
    opacity: 0;
  }
}

@keyframes ldrawer-slide {
  from {
    opacity: 0;
    transform: translateX(24px);
  }
}

.ldrawer__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-5);
  padding: var(--sp-5) var(--sp-6);
  border-bottom: 1px solid var(--c-line);
}

.ldrawer__title {
  font-size: var(--fs-md);
  font-weight: 650;
  letter-spacing: var(--ls-tight);
}

.ldrawer__desc {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.ldrawer__close {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: var(--r-1);
  color: var(--c-text-mute);
  font-size: var(--fs-sm);
}

.ldrawer__close:hover {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.ldrawer__close:active {
  background: var(--c-line);
}

.ldrawer__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: var(--sp-6);
}

.ldrawer__foot {
  padding: var(--sp-4) var(--sp-6);
  border-top: 1px solid var(--c-line);
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-4);
}
</style>
