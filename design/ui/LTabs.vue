<script setup lang="ts">
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'

defineProps<{
  modelValue: string
  items: { key: string; label: string; hint?: string }[]
}>()

const emit = defineEmits<{ 'update:modelValue': [string] }>()
</script>

<template>
  <TabsRoot
    :model-value="modelValue"
    class="ltabs"
    @update:model-value="(v) => emit('update:modelValue', String(v))"
  >
    <TabsList class="ltabs__list">
      <TabsTrigger
        v-for="item in items"
        :key="item.key"
        :value="item.key"
        class="ltabs__trigger"
      >
        {{ item.label }}
        <span v-if="item.hint" class="ltabs__hint">{{ item.hint }}</span>
      </TabsTrigger>
    </TabsList>
    <TabsContent v-for="item in items" :key="item.key" :value="item.key" class="ltabs__panel">
      <slot :name="item.key" />
    </TabsContent>
  </TabsRoot>
</template>

<style scoped>
.ltabs {
  display: block;
}

.ltabs__list {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: var(--sp-2);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-3);
}

.ltabs__trigger {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  height: var(--h-ctl-sm);
  padding: 0 var(--sp-4);
  border-radius: calc(var(--r-1) - 2px);
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
}

.ltabs__trigger[data-state='active'] {
  background: var(--c-surface);
  color: var(--c-text);
  box-shadow: var(--shadow-1);
}

.ltabs__hint {
  font-size: var(--fs-micro);
  color: inherit;
  opacity: 0.6;
}

.ltabs__panel {
  padding-top: var(--sp-5);
  outline: none;
}
</style>
