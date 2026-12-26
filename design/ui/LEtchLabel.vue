<script setup lang="ts">
/** 刻字标签：9.5px 全大写等宽丝印，用于表头与面板标注；中文不加字距、不进入正文。 */
withDefaults(
  defineProps<{
    text: string
    tone?: 'muted' | 'ink' | 'signal'
    as?: 'span' | 'div'
  }>(),
  { tone: 'muted', as: 'span' },
)
</script>

<template>
  <component :is="as" class="etch" :class="`etch--${tone}`">{{ text }}</component>
</template>

<style scoped>
.etch {
  display: inline-block;
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  font-weight: 500;
  line-height: 1.2;
  letter-spacing: var(--ls-micro);
  text-transform: uppercase;
  color: var(--c-muted);
}

.etch--ink {
  color: var(--c-etch);
}

.etch--signal {
  color: var(--c-signal);
}
</style>
