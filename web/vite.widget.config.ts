/**
 * 内嵌 widget 的独立构建：产物 `dist-widget/`，与主站 `dist/` 互不引用。
 *
 * 单独一份配置而不是在主配置里加 mode 分支：两条构建的 base、挂载点与
 * 产物目录都不同，混在一个文件里最容易「改主站顺手把 widget 构坏」。
 */
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig({
  plugins: [vue()],
  base: '/widget/',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      '@design': fileURLToPath(new URL('../design', import.meta.url)),
    },
  },
  build: {
    outDir: 'dist-widget',
    emptyOutDir: true,
    rollupOptions: {
      input: fileURLToPath(new URL('./widget.html', import.meta.url)),
    },
  },
})
