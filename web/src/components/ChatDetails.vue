<script setup lang="ts">
/**
 * 本次任务：把过程信息收进一个可折叠区域。
 * 宽屏常驻在任务右侧；窄屏放进抽屉，入口在头部菜单与等你确认条。
 */
import LButton from '@design/ui/LButton.vue'
import LEtchLabel from '@design/ui/LEtchLabel.vue'
import LLamp from '@design/ui/LLamp.vue'

export interface DetailCitation {
  title: string
  citation: string
  snippet: string
}

withDefaults(
  defineProps<{
    runId?: string
    runLabel?: string
    sessionCode?: string
    channel?: string
    duration?: string
    cost?: string
    tokens?: string
    phaseLabel?: string
    citations?: DetailCitation[]
    toolCount?: number
    pendingCount?: number
    endpointNote?: string
  }>(),
  {
    runId: '',
    runLabel: '任务编号',
    sessionCode: '—',
    channel: '',
    duration: '',
    cost: '',
    tokens: '',
    phaseLabel: '',
    citations: () => [],
    toolCount: 0,
    pendingCount: 0,
    endpointNote: '',
  },
)

const emit = defineEmits<{
  copyRun: []
  sync: []
  invokeTool: []
}>()

/** 片段来自分块原文，开头常带 Markdown 标记；展示时去掉符号、压平空白。 */
function cleanSnippet(text: string): string {
  return String(text || '')
    .replace(/^[#>\-*\s]+/, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/** 引用定位串常以文档名开头，标题已经单独显示，去掉重复的前缀。 */
function cleanRef(title: string, ref: string): string {
  const text = String(ref || '')
  if (title && text.startsWith(title)) {
    return text.slice(title.length).replace(/^[\s·]+/, '')
  }
  return text
}
</script>

<template>
  <div class="cdetail">
    <section class="cdetail__block">
      <LEtchLabel text="本次任务" />
      <dl class="cdetail__grid">
        <div>
          <dt>状态</dt>
          <dd>{{ phaseLabel || '—' }}</dd>
        </div>
        <div>
          <dt>耗时</dt>
          <dd>{{ duration || '—' }}</dd>
        </div>
        <div>
          <dt>费用</dt>
          <dd>{{ cost || '—' }}</dd>
        </div>
        <div>
          <dt>tokens</dt>
          <dd>{{ tokens || '—' }}</dd>
        </div>
        <div>
          <dt>模型来源</dt>
          <dd>{{ channel || '尚未运行' }}</dd>
        </div>
        <div>
          <dt>引用</dt>
          <dd>{{ citations.length }} 条</dd>
        </div>
        <div>
          <dt>工具</dt>
          <dd>{{ toolCount }} 次</dd>
        </div>
        <div>
          <dt>等你确认</dt>
          <dd>{{ pendingCount }} 项</dd>
        </div>
      </dl>
      <button
        v-if="runId"
        type="button"
        class="cdetail__run"
        :title="`复制${runLabel}`"
        @click="emit('copyRun')"
      >
        <span class="cdetail__run-label">{{ runLabel }}</span>
        <span class="cdetail__run-code is-mono">{{ runId }}</span>
      </button>
      <p v-else class="cdetail__hint">任务 {{ sessionCode }}，还没有执行记录</p>
      <p v-if="endpointNote" class="cdetail__hint">{{ endpointNote }}</p>
    </section>

    <section class="cdetail__block">
      <LEtchLabel text="引用清单" />
      <ul v-if="citations.length" class="cdetail__cites">
        <li v-for="(cite, index) in citations" :key="`cite-${index}`">
          <span class="cdetail__cite-title">{{ cite.title }}</span>
          <span class="cdetail__cite-ref is-mono">{{ cleanRef(cite.title, cite.citation) }}</span>
          <p class="cdetail__cite-snippet">{{ cleanSnippet(cite.snippet) }}</p>
        </li>
      </ul>
      <p v-else class="cdetail__hint">本轮没有引用。开启知识库检索后会出现。</p>
    </section>

    <section v-if="pendingCount" class="cdetail__block cdetail__block--warn">
      <span class="cdetail__pending">
        <LLamp state="warn" pulse />
        {{ pendingCount }} 项高风险调用等待处理
      </span>
      <p class="cdetail__hint">批准或拒绝在转录上方的「等你确认」条里完成。</p>
    </section>

    <section class="cdetail__block">
      <LEtchLabel text="调试与同步" />
      <div class="cdetail__acts">
        <LButton size="sm" variant="plain" @click="emit('sync')">同步一次</LButton>
        <LButton size="sm" variant="ghost" @click="emit('invokeTool')">触发沙箱工具</LButton>
      </div>
      <p class="cdetail__hint">沙箱工具是调试入口，未启用时后端会如实返回未执行。</p>
    </section>
  </div>
</template>

<style scoped>
.cdetail {
  display: flex;
  flex-direction: column;
}

.cdetail__block {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-4) var(--sp-5);
  border-bottom: 1px solid var(--c-line);
}

.cdetail__block:last-child {
  border-bottom: 0;
}

.cdetail__block--warn {
  background: var(--c-warn-wash);
}

.cdetail__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3) var(--sp-4);
  margin: 0;
}

.cdetail__grid dt {
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  letter-spacing: var(--ls-meta);
  color: var(--c-text-mute);
}

.cdetail__grid dd {
  margin: 2px 0 0;
  font-size: var(--fs-sm);
  color: var(--c-text);
  word-break: break-word;
}

.cdetail__run {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  align-self: flex-start;
  max-width: 100%;
  padding: 4px 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-pill);
  background: var(--c-surface-2);
  text-align: left;
}

.cdetail__run:hover {
  border-color: var(--c-accent-border);
  background: var(--c-accent-wash);
}

.cdetail__run:active {
  background: var(--c-accent-wash-2);
}

.cdetail__run-label {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.cdetail__run-code {
  font-size: var(--fs-meta);
  color: var(--c-accent);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cdetail__hint {
  font-size: var(--fs-micro);
  line-height: var(--lh-snug);
  color: var(--c-text-mute);
}

.cdetail__cites {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  margin: 0;
  padding: 0;
  list-style: none;
}

.cdetail__cites li {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--c-line);
  border-left: 2px solid var(--c-accent);
  border-radius: var(--r-1);
  background: var(--c-surface);
}

.cdetail__cite-title {
  font-size: var(--fs-sm);
  color: var(--c-text);
}

.cdetail__cite-ref {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.cdetail__cite-snippet {
  margin: 0;
  font-size: var(--fs-micro);
  line-height: var(--lh-snug);
  color: var(--c-text-dim);
}

.cdetail__pending {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--fs-sm);
  color: var(--c-warn);
}

.cdetail__acts {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
}

.is-mono {
  font-family: var(--f-mono);
  font-variant-numeric: tabular-nums;
}
</style>
