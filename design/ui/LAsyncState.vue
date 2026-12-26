<script setup lang="ts">
/**
 * 异步四态：加载 / 空 / 失败 / 未知。
 *
 * 为什么要有这个构件：24 个页面各写一套 `loading` 布尔 + 红字 + 空态，
 * 结果同一件事在每页的说法都不一样——断网时有的页显示「无法连接」，有的页
 * 直接空白；超时后有的页给「重试」，而重试可能造成重复执行与重复计费。
 *
 * 优先级固定为 未知 > 失败 > 加载 > 空 > 内容：
 * - 未知（超时/无响应）只给「刷新查看」，**不给重试**——服务端可能已经受理；
 * - 失败给「重试」与「复制诊断」，诊断串含页面、时间与原因，便于报障；
 * - 加载用骨架而不是转圈，避免整页高度跳动。
 *
 * 空态的下一步由调用方通过 `empty-action` 插槽给出，构件本身不猜业务动作。
 */
import { computed } from 'vue'
import LButton from '@design/ui/LButton.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LSkeleton from '@design/ui/LSkeleton.vue'
import { notify } from '@design/lib/toast'

const props = withDefaults(
  defineProps<{
    loading?: boolean
    /** 后端可读原因；空串表示没有失败 */
    error?: string
    /** 超时或无响应：结果未知，不能当失败处理 */
    unknown?: boolean
    empty?: boolean
    rows?: number
    emptyTitle?: string
    emptyHint?: string
    /** 只为排障：出现在复制出的诊断串里，如 "知识库列表" */
    context?: string
  }>(),
  {
    loading: false,
    error: '',
    unknown: false,
    empty: false,
    rows: 5,
    emptyTitle: '还没有内容',
    emptyHint: '',
    context: '',
  },
)

const emit = defineEmits<{ retry: []; refresh: [] }>()

const isUnknown = computed(() => props.unknown)
const hasError = computed(() => Boolean(props.error) && !props.unknown)

function diagnostics() {
  const page = typeof window === 'object' ? window.location.pathname : ''
  const when = new Date().toISOString()
  return [props.context || page, when, props.error].filter(Boolean).join(' · ')
}

async function copyDiagnostics() {
  const text = diagnostics()
  try {
    await navigator.clipboard.writeText(text)
    notify.ok('诊断信息已复制')
  } catch {
    // 剪贴板被浏览器拒绝时退回提示，不静默失败
    notify.info(`诊断信息：${text}`)
  }
}
</script>

<template>
  <div class="lasync">
    <div v-if="isUnknown" class="lasync__panel lasync__panel--unknown" role="status">
      <p class="lasync__title">结果未知</p>
      <p class="lasync__text">请求可能已被受理，刷新后再确认，避免重复执行。</p>
      <div class="lasync__acts">
        <LButton size="sm" @click="emit('refresh')">刷新查看</LButton>
      </div>
    </div>

    <div v-else-if="hasError" class="lasync__panel lasync__panel--error" role="alert">
      <p class="lasync__title">加载失败</p>
      <p class="lasync__text">{{ error }}</p>
      <div class="lasync__acts">
        <LButton size="sm" variant="solid" @click="emit('retry')">重试</LButton>
        <LButton size="sm" variant="ghost" @click="copyDiagnostics">复制诊断</LButton>
      </div>
      <slot name="error-extra" />
    </div>

    <LSkeleton v-else-if="loading" :rows="rows" />

    <LEmpty v-else-if="empty" :title="emptyTitle" :hint="emptyHint">
      <slot name="empty-action" />
    </LEmpty>

    <slot v-else />
  </div>
</template>

<style scoped>
.lasync {
  display: block;
}

.lasync__panel {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-6);
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  box-shadow: var(--shadow-2);
}

.lasync__panel--error {
  border-color: var(--c-danger-border);
}

.lasync__panel--unknown {
  border-color: var(--c-warn-border);
}

.lasync__title {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--c-text);
}

.lasync__text {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.lasync__acts {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-top: var(--sp-2);
}
</style>
