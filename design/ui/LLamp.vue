<script setup lang="ts">
/**
 * 方形灯位：珐琅面板上的状态指示灯。
 * 4 态（完成/待签/故障/运行）+ 熄灭，两档尺寸；不承担文字，状态必须同时有文字说明。
 */
withDefaults(
  defineProps<{
    state?: 'ok' | 'warn' | 'fault' | 'live' | 'off'
    size?: 'md' | 'lg'
    pulse?: boolean
  }>(),
  { state: 'off', size: 'md', pulse: false },
)
</script>

<template>
  <i class="lamp" :class="[`lamp--${state}`, { 'lamp--lg': size === 'lg', 'is-pulse': pulse }]" aria-hidden="true" />
</template>

<style scoped>
.lamp {
  width: var(--lamp-size);
  height: var(--lamp-size);
  flex: none;
  display: inline-block;
  border: 0;
  border-radius: 50%;
  background: var(--c-off);
}

.lamp--lg {
  width: var(--lamp-size-lg);
  height: var(--lamp-size-lg);
}

.lamp--ok {
  background: var(--c-ok);
}

.lamp--warn {
  background: var(--c-warn);
}

.lamp--fault {
  background: var(--c-fault);
}

.lamp--live {
  background: var(--c-lamp);
}

.lamp--off {
  background: var(--c-off);
}

@keyframes lamp-pulse {
  0%,
  100% {
    opacity: 0.42;
  }
  50% {
    opacity: 1;
  }
}

.is-pulse {
  animation: lamp-pulse var(--dur-pulse) var(--ease-loop) infinite;
}

/* 减速偏好由 base.css 统一兜底，构件内不再重复写一遍 */
@media (prefers-reduced-motion: reduce) {
  .is-pulse {
    animation: none;
    opacity: 1;
  }
}
</style>
