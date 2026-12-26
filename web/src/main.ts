import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import '@design/styles/fonts.css'
import '@design/styles/tokens.css'
import '@design/styles/base.css'
import { initTheme } from '@design'
import { applyBrand } from '@design/lib/brand'

initTheme()
// 品牌层叠在 tokens.css 之后：白名单内的变量与产品名在这里生效
applyBrand()
createApp(App).use(createPinia()).use(router).mount('#app')
