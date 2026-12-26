/**
 * 内嵌 widget 入口：只挂一个对话区，不带导航、不带工作台。
 *
 * 独立构建（`vite.widget.config.ts`），与主站互不引用：客户把 iframe 指向
 * `/widget/`，用 `/api-keys` 签发的令牌回答问题，不需要整站。
 */
import { createApp, h, ref } from 'vue'
import LButton from '@design/ui/LButton.vue'
import LInput from '@design/ui/LInput.vue'
import LSpinner from '@design/ui/LSpinner.vue'
import { client } from '@/api/client'
import { allowedOrigin, onHostMessage, postToHost } from '@/embed/bridge'
import { applyTheme } from '@design/lib/theme'
import '@design/styles/tokens.css'
import '@design/styles/base.css'

const VERSION = '0.1.0'

interface ChatMessage {
  role: 'user' | 'assistant'
  text: string
}

const Widget = {
  setup() {
    const messages = ref<ChatMessage[]>([])
    const draft = ref('')
    const busy = ref(false)
    const needAuth = ref(true)
    const sessionId = ref('')
    const origin = allowedOrigin()

    function token(): string {
      try {
        return localStorage.getItem('ruopu.embed.token') || ''
      } catch {
        return ''
      }
    }

    function setToken(value: string) {
      try {
        localStorage.setItem('ruopu.embed.token', value)
      } catch {
        /* 忽略：本次会话仍可用内存值 */
      }
      needAuth.value = !value
      if (value) postToHost({ type: 'ready', version: VERSION }, origin)
    }

    async function send(text: string) {
      if (!text.trim() || busy.value) return
      if (!token()) {
        postToHost({ type: 'auth_required' }, origin)
        needAuth.value = true
        return
      }
      busy.value = true
      messages.value = [...messages.value, { role: 'user', text }]
      draft.value = ''
      try {
        if (!sessionId.value) {
          const { data } = await client.post<{ id: string }>('/chat/sessions', { title: '内嵌对话' })
          sessionId.value = data.id
        }
        const { data } = await client.post<{ message_id?: string }>(
          `/chat/sessions/${sessionId.value}/messages`,
          { text },
        )
        const reply = (data as { reply?: string }).reply || '（已提交，结果请在平台上查看）'
        messages.value = [...messages.value, { role: 'assistant', text: reply }]
        postToHost(
          { type: 'done', sessionId: sessionId.value, messageId: data.message_id || '' },
          origin,
        )
      } catch (error) {
        const message = error instanceof Error ? error.message : '请求失败'
        messages.value = [...messages.value, { role: 'assistant', text: `没能完成：${message}` }]
        postToHost({ type: 'error', message }, origin)
      } finally {
        busy.value = false
      }
    }

    onHostMessage((message) => {
      if (message.type === 'token') setToken(message.token)
      if (message.type === 'theme') applyTheme(message.theme)
      if (message.type === 'question') void send(message.text)
    }, origin)

    if (token()) needAuth.value = false
    postToHost({ type: 'ready', version: VERSION }, origin)

    return () =>
      h('div', { class: 'widget' }, [
        h('div', { class: 'widget__log', role: 'log', 'aria-live': 'polite' }, [
          messages.value.length === 0
            ? h('p', { class: 'widget__hint' }, needAuth.value ? '等待宿主页注入访问令牌' : '直接提问即可')
            : messages.value.map((item, index) =>
                h('p', { key: index, class: `widget__msg widget__msg--${item.role}` }, item.text),
              ),
        ]),
        h('div', { class: 'widget__composer' }, [
          h(LInput, {
            modelValue: draft.value,
            placeholder: '问点什么…',
            'onUpdate:modelValue': (value: string) => {
              draft.value = value
            },
            onEnter: () => void send(draft.value),
          }),
          h(
            LButton,
            { size: 'sm', variant: 'solid', loading: busy.value, onClick: () => void send(draft.value) },
            () => '发送',
          ),
          busy.value ? h(LSpinner, { size: 12 }) : null,
        ]),
      ])
  },
}

const mount = document.getElementById('widget-root') || document.body
createApp(Widget).mount(mount)
