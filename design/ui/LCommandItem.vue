<script setup lang="ts">
import LLamp from '@design/ui/LLamp.vue'

withDefaults(
  defineProps<{
    active?: boolean
    label: string
    hint?: string
    group?: string
    shortcut?: string
    /** 左侧灯位：最近条目为 live，可执行导航为 ok，会改变状态的动作以琥珀提示 */
    state?: 'ok' | 'warn' | 'fault' | 'live' | 'off'
  }>(),
  { active: false, hint: '', group: '', shortcut: '', state: 'off' },
)

defineEmits<{ select: [] }>()
</script>

<template>
  <button
    type="button"
    class="lcmd-item"
    :class="{ 'is-active': active }"
    role="option"
    :aria-selected="active"
    @click="$emit('select')"
  >
    <LLamp :state="state" class="lcmd-item__lamp" />
    <span class="lcmd-item__body">
      <span class="lcmd-item__label">{{ label }}</span>
      <span v-if="hint" class="lcmd-item__hint">{{ hint }}</span>
    </span>
    <span v-if="group" class="lcmd-item__group">{{ group }}</span>
    <kbd v-if="shortcut" class="lcmd-item__key">{{ shortcut }}</kbd>
  </button>
</template>

<style scoped>
.lcmd-item {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  width: 100%;
  min-height: var(--h-row);
  padding: var(--sp-2) var(--sp-4);
  border-left: 3px solid transparent;
  border-radius: 0;
  text-align: left;
  color: var(--c-text-dim);
}

.lcmd-item.is-active {
  background: var(--c-lamp-soft);
  border-left-color: var(--c-signal);
  color: var(--c-text);
}

.lcmd-item__lamp {
  flex: none;
}

.lcmd-item__body {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: var(--sp-4);
}

.lcmd-item__label {
  font-size: var(--fs-sm);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lcmd-item__hint {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lcmd-item__group {
  flex: none;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--c-text-mute);
}

.lcmd-item__key {
  flex: none;
  padding: 1px 4px;
  border: 1px solid var(--c-groove-strong);
  border-radius: 0;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}
</style>
