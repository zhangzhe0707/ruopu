<script setup lang="ts">
import { computed, useAttrs } from 'vue'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

const props = withDefaults(
  defineProps<{
    modelValue?: string
    placeholder?: string
    rows?: number
    disabled?: boolean
    mono?: boolean
    invalid?: boolean
  }>(),
  { modelValue: '', rows: 3, disabled: false, mono: false, invalid: false },
)

const emit = defineEmits<{
  'update:modelValue': [string]
  keydown: [KeyboardEvent]
}>()

const attrs = useAttrs()
const field = useFieldA11y()
const controlAttrs = computed(() =>
  controlA11yAttrs(field, { id: attrs.id as string | undefined, invalid: props.invalid }),
)
</script>

<template>
  <textarea
    v-bind="controlAttrs"
    class="ltextarea"
    :class="{ 'is-mono': mono, 'is-invalid': invalid }"
    :value="modelValue"
    :rows="rows"
    :placeholder="placeholder"
    :disabled="disabled"
    @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
    @keydown="emit('keydown', $event)"
  />
</template>

<style scoped>
.ltextarea {
  display: block;
  width: 100%;
  resize: vertical;
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-1);
  background: var(--c-surface);
  box-shadow: var(--shadow-1);
  color: var(--c-text);
  font-size: var(--fs-sm);
  line-height: var(--lh-snug);
  outline: none;
  transition: border-color var(--dur-fast) var(--ease), box-shadow var(--dur-fast) var(--ease);
}

.ltextarea:focus {
  border-color: var(--c-accent);
  box-shadow: 0 0 0 3px var(--c-accent-wash);
  outline: none;
}

.ltextarea::placeholder {
  color: var(--c-text-mute);
}

.ltextarea.is-invalid {
  border-color: var(--c-danger);
  box-shadow: 0 0 0 3px var(--c-danger-wash);
}
</style>
