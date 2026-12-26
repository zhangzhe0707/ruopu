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
    align?: 'center' | 'top'
  }>(),
  { modelValue: false, title: '', description: '', width: 460, align: 'center' },
)

const emit = defineEmits<{ 'update:modelValue': [boolean] }>()
</script>

<template>
  <DialogRoot :open="modelValue" @update:open="(v: boolean) => emit('update:modelValue', v)">
    <DialogPortal>
      <DialogOverlay class="ldialog__overlay" />
      <DialogContent
        class="ldialog"
        :class="`ldialog--${align}`"
        :style="{ width: `${width}px` }"
      >
        <header class="ldialog__head">
          <div>
            <DialogTitle class="ldialog__title">{{ title }}</DialogTitle>
            <DialogDescription v-if="description" class="ldialog__desc">{{ description }}</DialogDescription>
          </div>
          <DialogClose class="ldialog__close" aria-label="关闭">✕</DialogClose>
        </header>
        <div class="ldialog__body"><slot /></div>
        <footer v-if="$slots.footer" class="ldialog__foot"><slot name="footer" /></footer>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

<style scoped>
.ldialog__overlay {
  position: fixed;
  inset: 0;
  z-index: var(--z-overlay);
  background: var(--c-scrim);
}

.ldialog {
  position: fixed;
  left: 50%;
  z-index: calc(var(--z-overlay) + 1);
  transform: translateX(-50%);
  display: flex;
  flex-direction: column;
  max-height: 86vh;
  border: 1px solid var(--c-line);
  border-radius: var(--r-3);
  background: var(--c-surface);
  box-shadow: var(--shadow-pop);
}

.ldialog--center {
  top: 50%;
  transform: translate(-50%, -50%);
}

.ldialog--top {
  top: 9vh;
}

/*
 * 入场：遮罩淡入 180ms，面板 240ms 微微上浮。
 * 退场不做动画——reka-ui 关闭时立刻卸载节点，硬做退场要开 forceMount，
 * 代价是焦点管理与无障碍用例都要重新验证；快速消失比「拖一下再消失」更干脆。
 */
.ldialog__overlay[data-state='open'] {
  animation: ldialog-fade var(--dur-2) var(--ease-out);
}

.ldialog[data-state='open'] {
  animation: ldialog-rise var(--dur-3) var(--ease-out);
}

@keyframes ldialog-fade {
  from {
    opacity: 0;
  }
}

@keyframes ldialog-rise {
  from {
    opacity: 0;
    scale: 0.98;
  }
}

.ldialog__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-5);
  padding: var(--sp-5) var(--sp-6);
  border-bottom: 1px solid var(--c-line);
}

.ldialog__title {
  font-size: var(--fs-md);
  font-weight: 650;
  letter-spacing: var(--ls-tight);
  color: var(--c-text);
}

.ldialog__desc {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.ldialog__close {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  color: var(--c-text-mute);
  font-size: var(--fs-sm);
  border-radius: var(--r-1);
}

.ldialog__close:hover {
  background: var(--c-surface-3);
  color: var(--c-text);
}

.ldialog__close:active {
  background: var(--c-line);
}

.ldialog__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: var(--sp-6);
}

.ldialog__foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--sp-4);
  padding: var(--sp-4) var(--sp-6);
  border-top: 1px solid var(--c-line);
}
</style>
