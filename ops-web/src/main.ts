import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import '@design/styles/fonts.css'
import '@design/styles/tokens.css'
import '@design/styles/base.css'
import { initTheme } from '@design'
import './styles/ops.css'

// 与租户端共用同一套主题：默认浅色，用户在顶栏切换后写入 localStorage。
initTheme()
createApp(App).use(router).mount('#app')
