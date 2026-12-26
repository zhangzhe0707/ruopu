<script setup lang="ts">
import { computed } from 'vue'
import { useFieldA11y } from '@design/lib/a11y'

withDefaults(
  defineProps<{
    modelValue: string
    options: { label: string; value: string }[]
    size?: 'sm' | 'md'
    /**
     * tabs：切换同页多个面板，语义为 tablist/tab；
     * filter：只是筛同一份数据（如「全部 / 进行中 / 已完成」），语义为 group + aria-pressed。
     * 之前两者都用 tablist，筛选器被读屏软件报成「标签页」是错的——没有对应的 tabpanel。
     */
    mode?: 'tabs' | 'filter'
    /** 控件组的可访问名，如「任务筛选」；不填时依赖可见上下文。 */
    label?: string
  }>(),
  { size: 'md', mode: 'tabs', label: '' },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()

/**
 * 放在 LField 里时（如「拓扑」这种表单单选项），用字段标签作为控件组名称；
 * 独立使用时退回 `label` 属性。两者都没有时会有可访问名缺失的风险，
 * 因此静态检查脚本会把「无 label 且不在 LField 内」标为违规。
 */
const field = useFieldA11y()
const groupLabelId = computed(() => (field?.labelId ? field.labelId : undefined))
</script>

<template>
  <div
    class="lseg"
    :class="`lseg--${size}`"
    :role="mode === 'tabs' ? 'tablist' : 'group'"
    :aria-labelledby="groupLabelId"
    :aria-label="groupLabelId ? undefined : label || undefined"
  >
    <button
      v-for="option in options"
      :key="option.value"
      type="button"
      :role="mode === 'tabs' ? 'tab' : undefined"
      :aria-selected="mode === 'tabs' ? option.value === modelValue : undefined"
      :aria-pressed="mode === 'filter' ? option.value === modelValue : undefined"
      class="lseg__item"
      :class="{ 'is-active': option.value === modelValue }"
      @click="emit('update:modelValue', option.value)"
    >
      {{ option.label }}
    </button>
  </div>
</template>

<style scoped>
.lseg {
  display: inline-flex;
  /* 放在 flex 列容器里时不要被拉满整行：分段控件是内联尺寸 */
  align-self: flex-start;
  align-items: stretch;
  height: var(--h-ctl);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-3);
  padding: var(--sp-2);
  gap: 2px;
}

.lseg--sm {
  height: var(--h-ctl-sm);
}

.lseg__item {
  display: inline-flex;
  align-items: center;
  padding: 0 var(--sp-4);
  border-radius: calc(var(--r-1) - 2px);
  font-size: var(--fs-meta);
  font-weight: 500;
  color: var(--c-text-mute);
  white-space: nowrap;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
}

.lseg--sm .lseg__item {
  padding: 0 var(--sp-3);
  font-size: var(--fs-micro);
}

.lseg__item:hover {
  color: var(--c-text);
}

.lseg__item:active {
  background: var(--c-surface-3);
}

.lseg__item.is-active {
  background: var(--c-surface);
  color: var(--c-text);
  font-weight: 600;
  box-shadow: var(--shadow-1);
}
</style>
