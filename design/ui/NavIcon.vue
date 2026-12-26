<script setup lang="ts">
/**
 * 线性图标集：只描边、不填色，跟随 currentColor。
 * 不引入图标库，避免多一个依赖与一套视觉语言。
 */
withDefaults(
  defineProps<{
    name: string
    size?: number
  }>(),
  { size: 18 },
)

const PATHS: Record<string, string[]> = {
  dashboard: ['M4 4h7v7H4z', 'M13 4h7v4h-7z', 'M13 10h7v10h-7z', 'M4 13h7v7H4z'],
  chat: ['M4 5h16v11H9l-4 4z', 'M8 9h8', 'M8 12.5h5'],
  knowledge: ['M5 4h9a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z', 'M17 7h2v13h-2', 'M8 8h6', 'M8 11.5h6'],
  sources: ['M4 7c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z', 'M4 7v5c0 1.7 3.6 3 8 3s8-1.3 8-3V7', 'M4 12v5c0 1.7 3.6 3 8 3s8-1.3 8-3v-5'],
  skills: ['M4 4h6v6H4z', 'M14 4h6v6h-6z', 'M4 14h6v6H4z', 'M14 14h6v6h-6z', 'M10 7h4', 'M7 10v4'],
  workflows: ['M4 6h5v4H4z', 'M15 4h5v4h-5z', 'M15 16h5v4h-5z', 'M9 8h3v10h3', 'M12 8V6h3'],
  schedules: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M12 7v5l3 2'],
  usage: ['M4 20h16', 'M7 20v-6', 'M12 20V8', 'M17 20v-9'],
  audit: ['M6 3h9l3 3v15H6z', 'M9 9h6', 'M9 13h6', 'M9 17h4'],
  admin: ['M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M3 20c0-2.8 2.2-5 5-5s5 2.2 5 5', 'M16 11a2.5 2.5 0 1 0 0-5', 'M15 15c2.8 0 5 2.2 5 5'],
  approvals: ['M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z', 'M9 12l2 2 4-4'],
  models: ['M7 7h10v10H7z', 'M10 10h4v4h-4z', 'M4 10h3M4 14h3M17 10h3M17 14h3M10 4v3M14 4v3M10 17v3M14 17v3'],
  keys: ['M14 10a4 4 0 1 0-3.5 4l-1 1H8v2H6v2H3v-3l6-6', 'M16 7h.01'],
  diagnostics: ['M3 12h4l2-5 3 10 2-5h7'],
  sun: ['M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M19 5l-1.5 1.5M6.5 17.5 5 19'],
  moon: ['M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z'],
  collapse: ['M14 6l-6 6 6 6'],
  expand: ['M10 6l6 6-6 6'],
  index: ['M4 7h16', 'M4 12h10', 'M4 17h6'],
}
</script>

<template>
  <svg
    class="nav-icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.6"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <path v-for="(d, index) in PATHS[name] || PATHS.dashboard" :key="index" :d="d" />
  </svg>
</template>

<style scoped>
.nav-icon {
  flex: none;
  display: block;
}
</style>
