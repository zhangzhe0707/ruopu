<script setup lang="ts">
/** 租户铭牌：名称 + 隔离形态，切角 7px 的金属牌，不用圆形头像。 */
withDefaults(
  defineProps<{
    name: string
    form?: string
    dense?: boolean
  }>(),
  { form: '', dense: false },
)
</script>

<template>
  <span class="plate" :class="{ 'is-dense': dense }">
    <b class="plate__name">{{ name }}</b>
    <em v-if="form" class="plate__form">{{ form }}</em>
  </span>
</template>

<style scoped>
.plate {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-4);
  height: 26px;
  padding: 0 var(--sp-5);
  border: 1px solid var(--c-groove-strong);
  border-radius: 0;
  background: var(--c-plate-2);
  clip-path: polygon(0 0, calc(100% - var(--cut-plate)) 0, 100% var(--cut-plate), 100% 100%, 0 100%);
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  letter-spacing: 0.12em;
  white-space: nowrap;
}

.is-dense {
  height: 22px;
  padding: 0 var(--sp-4);
  font-size: var(--fs-micro);
}

.plate__name {
  font-weight: 500;
  color: var(--c-ink);
  text-transform: uppercase;
}

.plate__form {
  font-style: normal;
  color: var(--c-muted);
}
</style>
