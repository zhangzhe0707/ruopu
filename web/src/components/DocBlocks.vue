<script setup lang="ts">
/**
 * 块正文渲染：把 `/blocks` 的五类块按原文顺序排出来。
 *
 * 之前知识库只有一段截断文本（snippet 320 字），标题层级、表格位置、图片说明
 * 全部丢失。这里按 `kind` 还原可读结构，每块带稳定锚点 `block-<ordinal>`，
 * 供引用定位与检索结果跳转使用。
 */
import { computed } from 'vue'

export interface DocBlockRow {
  ordinal: number
  kind: string
  level: number | null
  text: string
  page: number | null
  paragraph: number | null
}

const props = withDefaults(
  defineProps<{ blocks: DocBlockRow[]; highlight?: number | null }>(),
  { highlight: null },
)

const KIND_LABEL: Record<string, string> = {
  heading: '标题',
  paragraph: '段落',
  list: '列表',
  table: '表格',
  image: '图注',
}

const rows = computed(() => props.blocks)

function headingTag(level: number | null) {
  const safe = Math.min(Math.max(level ?? 3, 1), 6)
  return `h${safe}`
}
</script>

<template>
  <div class="blocks">
    <article
      v-for="block in rows"
      :id="`block-${block.ordinal}`"
      :key="block.ordinal"
      class="block"
      :class="[`block--${block.kind}`, { 'is-target': highlight === block.ordinal }]"
      :data-ordinal="block.ordinal"
    >
      <component :is="headingTag(block.level)" v-if="block.kind === 'heading'" class="block__heading">
        {{ block.text }}
      </component>
      <p v-else-if="block.kind === 'paragraph'" class="block__text">{{ block.text }}</p>
      <p v-else-if="block.kind === 'list'" class="block__text block__text--list">· {{ block.text }}</p>
      <figure v-else-if="block.kind === 'image'" class="block__figure">
        <figcaption class="block__caption">{{ block.text || '（图片无说明）' }}</figcaption>
      </figure>
      <p v-else-if="block.kind === 'table'" class="block__text block__text--table">
        {{ block.text }}
        <span class="block__badge">表格 · 见「表格」页</span>
      </p>
      <p v-else class="block__text">{{ block.text }}</p>

      <footer class="block__meta">
        <span class="block__kind">{{ KIND_LABEL[block.kind] || block.kind }}</span>
        <span v-if="block.page" class="block__page">第 {{ block.page }} 页</span>
        <span v-if="block.paragraph != null" class="block__para">段 {{ block.paragraph }}</span>
        <span class="block__ord">#{{ block.ordinal }}</span>
      </footer>
    </article>

    <p v-if="rows.length === 0" class="blocks__empty">这份文档还没有可展示的块。</p>
  </div>
</template>

<style scoped>
.blocks {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.block {
  padding: var(--sp-3) var(--sp-4);
  border-left: 2px solid transparent;
  border-radius: var(--r-1);
  scroll-margin-top: 96px;
}

.block:hover {
  background: var(--c-surface-2);
}

.block:active {
  background: var(--c-surface-3);
}

.block.is-target {
  border-left-color: var(--c-accent);
  background: var(--c-accent-wash);
}

.block__heading {
  font-size: var(--fs-body);
  font-weight: 500;
  color: var(--c-text);
  line-height: var(--lh-snug);
}

.block__text {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
  line-height: var(--lh-body);
  white-space: pre-wrap;
}

.block__text--list {
  padding-left: var(--sp-4);
}

.block__text--table {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-3);
}

.block__badge {
  padding: 1px 6px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.block__figure {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  padding: var(--sp-3);
  border: 1px dashed var(--c-line);
  border-radius: var(--r-1);
}

.block__caption {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.block__meta {
  display: flex;
  gap: var(--sp-3);
  margin-top: var(--sp-1);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  opacity: 0.75;
}

.blocks__empty {
  padding: var(--sp-6);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}
</style>
