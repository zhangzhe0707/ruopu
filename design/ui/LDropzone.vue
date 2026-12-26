<script setup lang="ts">
import { ref } from 'vue'

const props = withDefaults(
  defineProps<{
    accept?: string
    multiple?: boolean
    disabled?: boolean
    hint?: string
    compact?: boolean
  }>(),
  { accept: '', multiple: false, disabled: false, hint: '', compact: false },
)

const emit = defineEmits<{ files: [File[]] }>()
const dragging = ref(false)
const inputRef = ref<HTMLInputElement | null>(null)

function emitFiles(list: FileList | null) {
  if (!list || list.length === 0) return
  const files = Array.from(list)
  emit('files', files)
}

function onDrop(event: DragEvent) {
  dragging.value = false
  if (props.disabled) return
  emitFiles(event.dataTransfer?.files ?? null)
}

function openPicker() {
  if (props.disabled) return
  inputRef.value?.click()
}
</script>

<template>
  <div
    class="ldrop"
    :class="{ 'is-dragging': dragging, 'is-disabled': disabled, 'is-compact': compact }"
    role="button"
    tabindex="0"
    :aria-disabled="disabled"
    @click="openPicker"
    @keydown.enter.prevent="openPicker"
    @keydown.space.prevent="openPicker"
    @dragenter.prevent="dragging = true"
    @dragover.prevent="dragging = true"
    @dragleave.prevent="dragging = false"
    @drop.prevent="onDrop"
  >
    <span class="ldrop__mark" aria-hidden="true">⇪</span>
    <span class="ldrop__text">
      <slot>拖入文件，或点击选择</slot>
    </span>
    <span v-if="hint" class="ldrop__hint">{{ hint }}</span>
    <input
      ref="inputRef"
      class="ldrop__input"
      type="file"
      :accept="accept"
      :multiple="multiple"
      :disabled="disabled"
      @change="emitFiles(($event.target as HTMLInputElement).files)"
    />
  </div>
</template>

<style scoped>
.ldrop {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-1);
  padding: var(--sp-6) var(--sp-5);
  border: 1px dashed var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-sunken);
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
}

.ldrop.is-compact {
  padding: var(--sp-4);
}

.ldrop:hover:not(.is-disabled) {
  border-color: var(--c-accent-dim);
}

.ldrop:active:not(.is-disabled) {
  background: var(--c-surface-2);
}

.ldrop.is-dragging {
  border-color: var(--c-accent);
  background: var(--c-accent-wash);
}

.ldrop.is-disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.ldrop__mark {
  font-family: var(--f-mono);
  font-size: var(--fs-title);
  color: var(--c-accent-dim);
  line-height: 1;
}

.ldrop__text {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.ldrop__hint {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.ldrop__input {
  display: none;
}
</style>
