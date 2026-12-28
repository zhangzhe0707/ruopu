import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

const backendTarget = process.env.VITE_BACKEND_URL || 'http://127.0.0.1:8080'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      '@design': fileURLToPath(new URL('../design', import.meta.url)),
      // design/ 位于应用之外，裸依赖需要指回本应用的 node_modules，避免出现第二份 Vue
      vue: fileURLToPath(new URL('./node_modules/vue', import.meta.url)),
      'reka-ui': fileURLToPath(new URL('./node_modules/reka-ui', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    port: Number(process.env.WEB_PORT || 5173),
    strictPort: true,
    // design/ 在应用根目录之外：开发服务器默认只允许 web/，共享字体经
    // /@fs/ 访问会被 403。显式放开仓库根，生产构建不受影响。
    fs: { allow: [fileURLToPath(new URL('..', import.meta.url))] },
    proxy: {
      '/api': { target: backendTarget, changeOrigin: true },
      '/healthz': { target: backendTarget, changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
})
