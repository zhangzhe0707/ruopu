<script setup lang="ts">
withDefaults(
  defineProps<{
    items: { label: string; to?: string; mono?: boolean }[]
    dense?: boolean
  }>(),
  { dense: false },
)
</script>

<template>
  <nav class="lcrumb" :class="{ 'is-dense': dense }" aria-label="位置">
    <template v-for="(item, index) in items" :key="`${item.label}-${index}`">
      <span v-if="index > 0" class="lcrumb__sep" aria-hidden="true">/</span>
      <RouterLink v-if="item.to" :to="item.to" class="lcrumb__link" :class="{ 'is-mono': item.mono }">
        {{ item.label }}
      </RouterLink>
      <span v-else class="lcrumb__current" :class="{ 'is-mono': item.mono }" aria-current="page">
        {{ item.label }}
      </span>
    </template>
  </nav>
</template>

<style scoped>
.lcrumb {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  min-width: 0;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.is-dense {
  font-size: var(--fs-micro);
}

.lcrumb__sep {
  color: var(--c-line-strong);
}

.lcrumb__link {
  color: var(--c-text-mute);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lcrumb__link:hover {
  color: var(--c-accent);
  text-decoration: none;
}

.lcrumb__link:active {
  color: var(--c-accent-press);
}

.lcrumb__current {
  color: var(--c-text-dim);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
