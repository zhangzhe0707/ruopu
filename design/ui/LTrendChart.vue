<script setup lang="ts">
/**
 * 趋势图：纯 SVG 折线 + 面积填充。
 *
 * 不引 echarts/chart.js：全站只需要「一条线看走势」，引一个图表库要多 200KB
 * 和一套与令牌打架的配色。需要对比就画两张图，避免图例与配色失控。
 * 每个点带 `<title>`，悬停即可读值，不引浮层库。
 */
import { computed } from 'vue'
import type { TrendPoint } from '@design/lib/trend'

const props = withDefaults(
  defineProps<{
    points: TrendPoint[]
    height?: number
    label: string
    unit?: string
  }>(),
  { height: 120, unit: '' },
)

const W = 640
const PAD = 8

const sampled = computed(() => {
  const list = props.points
  if (list.length <= 96) return list
  const step = Math.ceil(list.length / 96)
  return list.filter((_, index) => index % step === 0)
})

const max = computed(() => Math.max(1, ...sampled.value.map((point) => point.y)))

const geometry = computed(() => {
  const list = sampled.value
  if (!list.length) return { line: '', area: '', dots: [] as { x: number; y: number; point: TrendPoint }[] }
  const span = Math.max(1, list.length - 1)
  const usable = W - PAD * 2
  const dots = list.map((point, index) => ({
    x: PAD + (usable * index) / span,
    y: PAD + (props.height - PAD * 2) * (1 - point.y / max.value),
    point,
  }))
  const line = dots.map((dot, index) => `${index ? 'L' : 'M'}${dot.x.toFixed(1)} ${dot.y.toFixed(1)}`).join(' ')
  const area = `${line} L${dots[dots.length - 1].x.toFixed(1)} ${props.height - PAD} L${dots[0].x.toFixed(1)} ${props.height - PAD} Z`
  return { line, area, dots }
})

const summary = computed(() => {
  if (!sampled.value.length) return `${props.label}：暂无数据`
  const total = sampled.value.reduce((sum, point) => sum + point.y, 0)
  return `${props.label}：共 ${sampled.value.length} 个点，最高 ${max.value}${props.unit}，合计 ${total}${props.unit}`
})
</script>

<template>
  <figure class="ltrend">
    <svg
      :viewBox="`0 0 ${W} ${height}`"
      :height="height"
      role="img"
      :aria-label="summary"
      preserveAspectRatio="none"
    >
      <path class="ltrend__area" :d="geometry.area" />
      <path class="ltrend__line" :d="geometry.line" />
      <circle
        v-for="dot in geometry.dots"
        :key="`${dot.point.x}-${dot.x}`"
        :cx="dot.x"
        :cy="dot.y"
        r="1.6"
        class="ltrend__dot"
      >
        <title>{{ dot.point.x }}：{{ dot.point.y }}{{ unit }}</title>
      </circle>
    </svg>
    <figcaption class="ltrend__cap">
      <span>{{ label }}</span>
      <span class="ltrend__max">峰值 {{ max }}{{ unit }}</span>
    </figcaption>
  </figure>
</template>

<style scoped>
.ltrend {
  width: 100%;
}

.ltrend svg {
  display: block;
  width: 100%;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
}

.ltrend__area {
  fill: var(--c-accent);
  fill-opacity: 0.12;
  stroke: none;
}

.ltrend__line {
  fill: none;
  stroke: var(--c-accent);
  stroke-width: 1.4;
  stroke-linejoin: round;
  vector-effect: non-scaling-stroke;
}

.ltrend__dot {
  fill: var(--c-accent);
}

.ltrend__cap {
  display: flex;
  justify-content: space-between;
  margin-top: var(--sp-1);
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.ltrend__max {
  font-family: var(--f-mono);
}
</style>
