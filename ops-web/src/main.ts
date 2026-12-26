import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import '@design/styles/fonts.css'
import '@design/styles/tokens.css'
import '@design/styles/base.css'
import { applyTheme } from '@design'
import './styles/ops.css'

// 运营台保持深色：共享令牌的默认主题已改为浅色，这里显式锁定，避免运营台外观被租户端改版带走。
applyTheme('dark')
createApp(App).use(router).mount('#app')
