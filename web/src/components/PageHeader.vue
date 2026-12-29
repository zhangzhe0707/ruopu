<script setup lang="ts">
import LBreadcrumb from '@design/ui/LBreadcrumb.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'

withDefaults(
  defineProps<{
    title: string
    kicker?: string
    description?: string
    crumbs?: { label: string; to?: string }[]
  }>(),
  { kicker: '', description: '', crumbs: () => [] },
)
</script>

<template>
  <header class="phead">
    <LBreadcrumb v-if="crumbs.length" :items="crumbs" dense class="phead__crumbs" />
    <div class="phead__row">
      <div class="phead__id">
        <LEtchLabel v-if="kicker" :text="kicker" tone="signal" class="phead__kicker" />
        <h1 class="phead__title">{{ title }}</h1>
      </div>
      <div v-if="$slots.actions" class="phead__actions"><slot name="actions" /></div>
    </div>
    <p v-if="description" class="phead__desc">{{ description }}</p>
    <div v-if="$slots.meta" class="phead__meta"><slot name="meta" /></div>
  </header>
</template>

<style scoped>
.phead {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: var(--sp-5);
  border-bottom: 1px solid var(--c-line);
}

.phead__crumbs {
  margin-bottom: var(--sp-1);
}

.phead__row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-5);
  flex-wrap: wrap;
}

.phead__id {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  min-width: 0;
}

.phead__title {
  font-family: var(--f-display);
  font-size: 30px;
  font-weight: 400;
  letter-spacing: var(--ls-display);
  line-height: var(--lh-tight);
  color: var(--c-ink);
}

.phead__actions {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}

.phead__desc {
  max-width: 72ch;
  font-size: var(--fs-body);
  line-height: var(--lh-snug);
  color: var(--c-text-dim);
}

.phead__meta {
  display: flex;
  align-items: center;
  gap: var(--sp-5);
  flex-wrap: wrap;
  margin-top: var(--sp-1);
}
</style>
