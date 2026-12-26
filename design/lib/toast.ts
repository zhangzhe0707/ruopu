import { reactive } from 'vue'

export type ToastTone = 'neutral' | 'accent' | 'ok' | 'danger'

export interface ToastEntry {
  id: number
  text: string
  tone: ToastTone
}

const state = reactive<{ items: ToastEntry[] }>({ items: [] })
let seq = 0

export function useToasts() {
  return state
}

export function dismissToast(id: number) {
  const index = state.items.findIndex((item) => item.id === id)
  if (index >= 0) state.items.splice(index, 1)
}

export function toast(text: string, tone: ToastTone = 'neutral', ttl = 3600) {
  seq += 1
  const id = seq
  state.items.push({ id, text, tone })
  if (state.items.length > 4) state.items.shift()
  if (ttl > 0) {
    setTimeout(() => dismissToast(id), ttl)
  }
  return id
}

export const notify = {
  info: (text: string) => toast(text, 'neutral'),
  ok: (text: string) => toast(text, 'ok'),
  accent: (text: string) => toast(text, 'accent'),
  error: (text: string) => toast(text, 'danger', 6000),
}
