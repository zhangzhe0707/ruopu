<script setup lang="ts">
/** 待签方印：-1.5° 描边方印，只出现在真正需要签字的地方。 */
withDefaults(
  defineProps<{
    text?: string
    tone?: 'signal' | 'ok' | 'fault'
  }>(),
  { text: '待签', tone: 'signal' },
)
</script>

<template>
  <span class="stamp" :class="`stamp--${tone}`">{{ text }}</span>
</template>

<style scoped>
.stamp {
  display: inline-block;
  padding: 3px var(--sp-3);
  border: 1px solid var(--c-signal);
  border-radius: 0;
  color: var(--c-signal);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  line-height: 1;
  letter-spacing: 0.1em;
  white-space: nowrap;
  transform: rotate(-1.5deg);
}

.stamp--ok {
  border-color: var(--c-ok);
  color: var(--c-ok);
}

.stamp--fault {
  border-color: var(--c-fault);
  color: var(--c-fault);
}
</style>
