<script setup lang="ts">
/**
 * 密钥展示：BYOK 密钥、接入密钥、Webhook 密钥。
 *
 * 默认只显示提示串（后端给的 `sk-…abcd` 或「已保存」），点「显示」才解密
 * 显示 5 秒并自动收回——留一个永久明文的页面，等于把密钥贴在屏幕上。
 * 值只存在于组件内存：不写 localStorage、不进日志、不落 `data-*`。
 */
import { computed, onBeforeUnmount, ref } from 'vue'
import { notify } from '@design/lib/toast'

const props = withDefaults(
  defineProps<{
    value?: string
    hint?: string
    copyable?: boolean
    revealable?: boolean
    label?: string
  }>(),
  { value: '', hint: '', copyable: true, revealable: false, label: '密钥' },
)

const emit = defineEmits<{ copy: [] }>()

const revealed = ref(false)
let timer: ReturnType<typeof setTimeout> | null = null

const shown = computed(() => {
  if (revealed.value && props.value) return props.value
  return props.hint || '••••••••'
})

function toggle() {
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
  if (revealed.value) {
    revealed.value = false
    return
  }
  revealed.value = true
  timer = setTimeout(() => {
    revealed.value = false
    timer = null
  }, 5000)
}

async function copy() {
  try {
    await navigator.clipboard.writeText(props.value)
    notify.ok('已复制')
    emit('copy')
  } catch {
    notify.error('浏览器拒绝了剪贴板访问')
  }
}

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <span class="lsecret">
    <code class="lsecret__value" :class="{ 'is-revealed': revealed }" :aria-label="label">
      {{ shown }}
    </code>
    <button
      v-if="revealable && value"
      type="button"
      class="lsecret__btn"
      :aria-pressed="revealed ? 'true' : 'false'"
      @click="toggle"
    >
      {{ revealed ? '隐藏' : '显示 5 秒' }}
    </button>
    <button
      v-if="copyable && value"
      type="button"
      class="lsecret__btn"
      aria-label="复制"
      @click="copy"
    >
      复制
    </button>
    <span class="lsecret__live" aria-live="polite">{{ revealed ? '密钥已显示，5 秒后自动隐藏' : '' }}</span>
  </span>
</template>

<style scoped>
.lsecret {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}

.lsecret__value {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  padding: 2px var(--sp-2);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.lsecret__value.is-revealed {
  color: var(--c-text);
  border-color: var(--c-accent-border);
}

.lsecret__btn {
  height: 22px;
  padding: 0 var(--sp-2);
  border-radius: var(--r-1);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.lsecret__btn:hover {
  background: var(--c-surface-2);
  color: var(--c-text);
}

.lsecret__btn:active {
  background: var(--c-surface-3);
}

.lsecret__live {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
