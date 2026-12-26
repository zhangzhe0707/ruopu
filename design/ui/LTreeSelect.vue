<script setup lang="ts">
/**
 * 树形下拉：成员所属部门、知识库目录这类「层级里挑一个」的场景。
 *
 * 内部复用 `LTree`，触发器只负责开合与回填标签；展开状态不跨次保留，
 * 避免下次打开时停在一个用户早已忘记的位置。
 */
import { computed, ref } from 'vue'
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui'
import LTree from '@design/ui/LTree.vue'
import { flattenTree, type TreeNode } from '@design/lib/tree'
import { controlA11yAttrs, useFieldA11y } from '@design/lib/a11y'

const props = withDefaults(
  defineProps<{
    modelValue?: string
    nodes: TreeNode[]
    label: string
    placeholder?: string
    disabled?: boolean
  }>(),
  { modelValue: '', placeholder: '请选择', disabled: false },
)

const emit = defineEmits<{ 'update:modelValue': [string] }>()
const field = useFieldA11y()
const open = ref(false)

const selectedLabel = computed(
  () => flattenTree(props.nodes).find((node) => node.id === props.modelValue)?.label ?? '',
)
const triggerAttrs = computed(() => controlA11yAttrs(field))

function pick(id: string) {
  emit('update:modelValue', id)
  open.value = false
}
</script>

<template>
  <PopoverRoot v-model:open="open">
    <PopoverTrigger as-child>
      <button
        v-bind="triggerAttrs"
        type="button"
        class="ltreesel"
        :class="{ 'is-empty': !selectedLabel }"
        :disabled="disabled"
        aria-haspopup="tree"
        :aria-expanded="open ? 'true' : 'false'"
      >
        <span class="ltreesel__value">{{ selectedLabel || placeholder }}</span>
        <span class="ltreesel__chevron" aria-hidden="true">▾</span>
      </button>
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent class="ltreesel__panel" :side-offset="4" align="start">
        <LTree
          :nodes="nodes"
          :selected="modelValue"
          :label="label"
          @update:selected="pick"
        />
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>

<style scoped>
.ltreesel {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  width: 100%;
  height: var(--h-ctl);
  padding: 0 var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--fs-sm);
  text-align: left;
}

.ltreesel:hover:not(:disabled) {
  border-color: var(--c-line-strong);
}

.ltreesel:active:not(:disabled) {
  background: var(--c-surface-2);
}

.ltreesel:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: 1px;
}

.ltreesel.is-empty .ltreesel__value {
  color: var(--c-text-mute);
}

.ltreesel__value {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ltreesel__chevron {
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
}
</style>

<!-- 面板经 PopoverPortal 出去，PopoverContent 拿不到作用域属性，见 LMenu.vue 的说明。 -->
<style>

.ltreesel__panel {
  width: 260px;
  padding: var(--sp-1);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  z-index: var(--z-popover);
}
</style>
