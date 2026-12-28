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
      vue: fileURLToPath(new URL('./node_modules/vue', import.meta.url)),
      'reka-ui': fileURLToPath(new URL('./node_modules/reka-ui', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    port: Number(process.env.OPS_PORT || 5174),
    strictPort: true,
    // 与租户端一致：共享 design/fonts 位于应用根之外
    fs: { allow: [fileURLToPath(new URL('..', import.meta.url))] },
    proxy: {
      '/api': { target: backendTarget, changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
})
