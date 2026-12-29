<script setup lang="ts">
/**
 * 首次上手三步：建管理员 → 接模型 → 传第一份文档。
 *
 * 为什么放在工作台顶部而不是「帮助中心」：私有化客户最常卡住的地方不是功能
 * 不会用，而是「装完不知道该干什么」——尤其第 2 步，模型没接上，对话看似
 * 正常，其实走的是备用通道。三格全绿后折叠成一行，不再占版面。
 *
 * 判定只用已有接口，不新增后端字段：
 * - 第 1 格 `GET /api/meta` 的 `initialized`；
 * - 第 2 格 `channel.kind` 属于 tenant/platform（stub 不算）；
 * - 第 3 格文档数 > 0。
 */
import { computed, ref, watch } from 'vue'
import LButton from '@design/ui/LButton.vue'
import LLamp from '@design/ui/LLamp.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'

const props = withDefaults(
  defineProps<{
    initialized?: boolean
    channelKind?: string
    documents?: number
    /** 折叠状态存 localStorage，避免每次进工作台都看到已完成的三格 */
    storageKey?: string
  }>(),
  { initialized: true, channelKind: 'stub', documents: 0, storageKey: 'ruopu.onboarding.collapsed' },
)

const emit = defineEmits<{ go: [string] }>()

interface Step {
  key: string
  label: string
  hint: string
  done: boolean
  to: string
}

const steps = computed<Step[]>(() => [
  {
    key: 'owner',
    label: '建管理员',
    hint: props.initialized ? '管理员已就绪' : '还没有管理员账号，先完成初始化',
    done: props.initialized,
    to: '',
  },
  {
    key: 'model',
    label: '接模型',
    hint:
      props.channelKind === 'tenant' || props.channelKind === 'platform'
        ? '真实模型已接通'
        : '当前是备用通道，回答不走真实模型；接入后回答才有依据',
    done: props.channelKind === 'tenant' || props.channelKind === 'platform',
    to: '/models',
  },
  {
    key: 'document',
    label: '传第一份文档',
    hint: props.documents > 0 ? `已入库 ${props.documents} 份文档` : '支持 md / txt / pdf / docx / xlsx / pptx',
    done: props.documents > 0,
    to: '/knowledge?upload=1',
  },
])

const allDone = computed(() => steps.value.every((step) => step.done))

function readCollapsed(): boolean {
  if (typeof window !== 'object') return false
  try {
    return window.localStorage.getItem(props.storageKey) === '1'
  } catch {
    return false
  }
}

const collapsed = ref(readCollapsed())

watch(allDone, (done) => {
  if (done) collapsed.value = true
}, { immediate: true })

function toggle() {
  collapsed.value = !collapsed.value
  try {
    window.localStorage.setItem(props.storageKey, collapsed.value ? '1' : '0')
  } catch {
    /* 隐私模式下写不进去，本次会话内仍然可用 */
  }
}
</script>

<template>
  <section class="onb" :class="{ 'is-done': allDone, 'is-collapsed': collapsed && allDone }">
    <header class="onb__head">
      <LEtchLabel text="GETTING STARTED" />
      <span class="onb__count">{{ steps.filter((step) => step.done).length }} / {{ steps.length }}</span>
      <button v-if="allDone" type="button" class="onb__toggle" :aria-expanded="collapsed ? 'false' : 'true'" @click="toggle">
        {{ collapsed ? '展开' : '收起' }}
      </button>
    </header>

    <ol v-if="!collapsed || !allDone" class="onb__list">
      <li v-for="(step, index) in steps" :key="step.key" class="onb__step" :class="{ 'is-done': step.done }">
        <LLamp :state="step.done ? 'ok' : index === 0 ? 'warn' : 'off'" />
        <span class="onb__no">{{ index + 1 }}</span>
        <span class="onb__label">{{ step.label }}</span>
        <span class="onb__hint">{{ step.hint }}</span>
        <LButton v-if="!step.done && step.to" size="sm" variant="outline" @click="emit('go', step.to)">
          去完成
        </LButton>
      </li>
    </ol>
    <p v-else class="onb__done">三步都完成了。接下来可以在对话里提第一个问题。</p>
  </section>
</template>

<style scoped>
.onb {
  border: 1px solid var(--c-line);
  border-radius: var(--r-2);
  background: var(--c-surface);
  padding: var(--sp-3) var(--sp-4);
}

.onb.is-done {
  border-color: var(--c-ok-border);
}

.onb__head {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}

.onb__count {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.onb__toggle {
  margin-left: auto;
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.onb__toggle:hover {
  color: var(--c-text);
}

.onb__toggle:active {
  color: var(--c-accent);
}

.onb__list {
  margin-top: var(--sp-2);
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.onb__step {
  display: grid;
  grid-template-columns: 10px 18px 120px minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-1) 0;
  font-size: var(--fs-meta);
}

.onb__step.is-done .onb__label {
  color: var(--c-text-mute);
  text-decoration: line-through;
}

.onb__no {
  font-family: var(--f-mono);
  color: var(--c-text-mute);
  font-size: var(--fs-micro);
}

.onb__label {
  font-weight: 500;
  color: var(--c-text);
}

.onb__hint {
  color: var(--c-text-dim);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.onb__done {
  margin-top: var(--sp-2);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}
</style>
