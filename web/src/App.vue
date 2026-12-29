<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import CommandPalette from '@/components/CommandPalette.vue'
import NavIcon from '@design/ui/NavIcon.vue'
import { ALERTS_ITEM, visibleItems, visibleMore, visiblePrimary } from '@/navigation'
import { client } from '@/api/client'
import { useSession } from '@/stores/session'
import LMenu from '@design/ui/LMenu.vue'
import LToaster from '@design/ui/LToaster.vue'
import { readTheme, toggleTheme, type ThemeName } from '@design'
import { t } from '@/lib/t'

interface OverviewTenant {
  id: string
  name: string
  sales_mode: string
  plan: string
  role: string
}

interface Overview {
  tenant: OverviewTenant
  pending_approvals: number
}

interface MenuEntry {
  key: string
  label: string
  hint?: string
  danger?: boolean
  separator?: boolean
}

/** 窄屏阈值：低于此宽度时一级导航全部收进「更多」。 */
const NARROW = 900

const route = useRoute()
const router = useRouter()
const session = useSession()

const paletteOpen = ref(false)
const tenant = ref<OverviewTenant | null>(null)
const pending = ref(0)
const theme = ref<ThemeName>(readTheme())
const narrow = ref(false)
const seqHint = ref(false)

/** 序列键：先按 g，再按入口上的字母/数字；1.2 秒内没有第二键就失效。 */
const SEQ_WINDOW_MS = 1200
let seqPressedAt = 0
let seqHintTimer: number | null = null

const isPublic = computed(() => Boolean(route.meta.public))
const pageTitle = computed(() => String(route.meta.title ?? ''))

const primaryItems = computed(() => visiblePrimary(session.isAdmin))
const moreItemsVisible = computed(() => visibleMore(session.isAdmin))

const tenantName = computed(() => tenant.value?.name || session.tenant?.name || '')

const today = computed(() => {
  const now = new Date()
  const week = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][now.getDay()]
  return `${now.getMonth() + 1}月${now.getDate()}日 ${week}`
})

const alertItem = ALERTS_ITEM

/** 「更多」菜单：窄屏时把一级导航也并进来，保证所有入口都能到达。 */
const moreMenu = computed<MenuEntry[]>(() => {
  const list: MenuEntry[] = []
  if (narrow.value) {
    for (const item of primaryItems.value) {
      list.push({ key: item.path, label: item.label, hint: item.hint })
    }
    if (list.length && moreItemsVisible.value.length) {
      list.push({ key: '__sep', label: '', separator: true })
    }
  }
  for (const item of moreItemsVisible.value) {
    list.push({ key: item.path, label: item.label, hint: item.hint })
  }
  return list
})

const accountMenu = computed<MenuEntry[]>(() => {
  const items: MenuEntry[] = [{ key: '/', label: '首页' }]
  if (session.isAdmin) items.push({ key: '/admin', label: '团队设置' })
  items.push({ key: 'logout', label: '退出登录', danger: true, separator: true })
  return items
})

function isActive(path: string): boolean {
  if (path === '/') return route.path === '/'
  return route.path === path || route.path.startsWith(`${path}/`)
}

function onThemeToggle() {
  theme.value = toggleTheme(theme.value)
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

function showSeqHint() {
  seqHint.value = true
  if (seqHintTimer !== null) window.clearTimeout(seqHintTimer)
  seqHintTimer = window.setTimeout(() => {
    seqHint.value = false
    seqHintTimer = null
  }, SEQ_WINDOW_MS)
}

function onSequenceKey(event: KeyboardEvent) {
  if (event.metaKey || event.ctrlKey || event.altKey) return
  if (isTypingTarget(event.target)) return

  if (event.key === 'g' || event.key === 'G') {
    seqPressedAt = Date.now()
    showSeqHint()
    return
  }
  if (!seqPressedAt) return
  if (Date.now() - seqPressedAt > SEQ_WINDOW_MS) {
    seqPressedAt = 0
    return
  }
  const item = visibleItems(session.isAdmin).find(
    (entry) => entry.shortcut && entry.shortcut.toLowerCase() === event.key.toLowerCase(),
  )
  if (!item) return
  event.preventDefault()
  seqPressedAt = 0
  seqHint.value = false
  void router.push(item.path)
}

function onResize() {
  narrow.value = window.innerWidth < NARROW
}

async function loadShellData() {
  if (!session.authed) {
    tenant.value = null
    pending.value = 0
    return
  }
  try {
    const { data } = await client.get<Overview>('/workspace/overview')
    tenant.value = data.tenant
    pending.value = Number(data.pending_approvals ?? 0)
  } catch {
    tenant.value = null
    pending.value = 0
  }
}

function onAccountMenu(key: string) {
  if (key === 'logout') {
    session.logout()
    void router.push('/login')
    return
  }
  void router.push(key)
}

function onMoreMenu(key: string) {
  if (!key.startsWith('/')) return
  void router.push(key)
}

onMounted(async () => {
  onResize()
  window.addEventListener('resize', onResize)
  window.addEventListener('keydown', onSequenceKey)
  await session.restore()
  await loadShellData()
  if (!session.authed && !isPublic.value) {
    void router.push({ name: 'login', query: { next: route.fullPath } })
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('keydown', onSequenceKey)
  if (seqHintTimer !== null) window.clearTimeout(seqHintTimer)
})

watch(
  () => session.authed,
  () => {
    void loadShellData()
  },
)

watch(
  () => route.fullPath,
  () => {
    void loadShellData()
  },
)
</script>

<template>
  <div class="shell" :class="{ 'is-public': isPublic }">
    <!-- 跳转链接：键盘与读屏用户不必每次穿过多达十余项导航才能进入正文 -->
    <a v-if="!isPublic" class="skip" href="#main">{{ t('shell.skipToContent') }}</a>

    <header v-if="!isPublic" class="masthead">
      <div class="topline">
        <RouterLink to="/" class="brand" aria-label="Ruopu 首页">
          <!-- 品牌标记（IBM 2x 网格）：四格方块，右下角点亮为 IBM 蓝 -->
          <svg class="brand__mark" viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
            <rect x="0" y="0" width="11" height="11" fill="var(--c-text)" />
            <rect x="13" y="0" width="11" height="11" fill="var(--c-text)" />
            <rect x="0" y="13" width="11" height="11" fill="var(--c-text)" />
            <rect x="13" y="13" width="11" height="11" fill="var(--c-accent)" />
          </svg>
          <span class="brand__name">RUOPU</span>
        </RouterLink>

        <span v-if="tenantName" class="tenant" :title="tenantName">
          <span class="tenant__dot" aria-hidden="true" />
          {{ tenantName }}
        </span>

        <RouterLink
          :to="alertItem.path"
          class="alert"
          :class="{ 'is-on': pending > 0 }"
          :title="alertItem.hint"
          :aria-label="`${alertItem.label} ${pending}`"
        >
          <span class="alert__label">{{ alertItem.label }}</span>
          <span class="alert__label-short">{{ t('shell.confirmShort') }}</span>
          <b class="alert__count">{{ pending }}</b>
        </RouterLink>

        <span class="topline__spacer" />

        <span class="today">{{ today }}</span>

        <button type="button" class="cmd" @click="paletteOpen = true" aria-label="打开索引">
          <NavIcon name="index" :size="16" />
          <span class="cmd__text">搜索或跳转</span>
          <kbd>Ctrl K</kbd>
        </button>

        <button
          type="button"
          class="icon-btn"
          :aria-label="theme === 'light' ? '切换到深色主题' : '切换到浅色主题'"
          :title="theme === 'light' ? '当前浅色，点击切换深色' : '当前深色，点击切换浅色'"
          @click="onThemeToggle"
        >
          <NavIcon :name="theme === 'light' ? 'moon' : 'sun'" :size="16" />
        </button>

        <LMenu :items="accountMenu" @select="onAccountMenu">
          <template #trigger>
            <button type="button" class="avatar" :title="session.displayName" :aria-label="`账户菜单：${session.displayName}`">
              {{ session.displayName.slice(0, 1).toUpperCase() }}
            </button>
          </template>
        </LMenu>
      </div>

      <nav class="navrow" aria-label="主导航">
        <template v-if="!narrow">
          <RouterLink
            v-for="item in primaryItems"
            :key="item.path"
            :to="item.path"
            class="navrow__item"
            :class="{ 'is-active': isActive(item.path) }"
            :aria-current="isActive(item.path) ? 'page' : undefined"
          >
            {{ item.label }}
          </RouterLink>
        </template>

        <LMenu :items="moreMenu" @select="onMoreMenu">
          <template #trigger>
            <button
              type="button"
              class="navrow__item navrow__more"
              :class="{ 'is-active': moreItemsVisible.some((item) => isActive(item.path)) }"
            >
              更多
              <svg class="navrow__caret" viewBox="0 0 8 5" width="8" height="5" aria-hidden="true">
                <path d="M1 1l3 3 3-3" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" />
              </svg>
            </button>
          </template>
        </LMenu>

        <span class="navrow__spacer" />

        <span v-if="seqHint" class="seqhint" role="status">g … 按入口键跳转</span>
      </nav>
    </header>

    <main id="main" class="shell__main" tabindex="-1">
      <RouterView v-slot="{ Component }">
        <component :is="Component" />
      </RouterView>
    </main>

    <CommandPalette v-model:open="paletteOpen" :key="String(route.fullPath)" />
    <LToaster />
  </div>
</template>

<style scoped>
.skip {
  position: absolute;
  left: 8px;
  top: -40px;
  z-index: 40;
  padding: 8px 14px;
  background: var(--c-ink);
  color: var(--c-bg);
  font-size: var(--fs-meta);
  border-radius: var(--r-1);
  transition: top var(--dur-fast) var(--ease);
}

.skip:focus {
  top: 8px;
}

.shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--c-bg);
}

.masthead {
  flex: none;
  position: sticky;
  top: 0;
  z-index: 20;
  background: var(--c-surface);
  border-bottom: 1px solid var(--c-line);
}

/* ---------- 顶条：56px（IBM 式扁平 masthead） ---------- */
.topline {
  display: flex;
  align-items: center;
  gap: var(--sp-5);
  height: var(--h-rail);
  /* 顶栏内容与页面内容同宽对齐；bar 本身仍铺满，分隔线不出现缺口 */
  padding-inline: max(var(--pad-page), calc((100% - var(--w-content)) / 2 + var(--pad-page)));
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
  color: var(--c-text);
  text-decoration: none;
}

.brand:hover {
  color: var(--c-text);
  text-decoration: none;
}

.brand:active {
  opacity: 0.78;
}

.brand__mark {
  flex: none;
  display: block;
}

.brand__name {
  font-family: var(--f-display);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.14em;
  color: var(--c-text);
}

.tenant {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.tenant__dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--c-ok);
}

.alert {
  display: inline-flex;
  align-items: center;
  flex: none;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
  white-space: nowrap;
  text-decoration: none;
}

.alert__label-short {
  display: none;
}

.alert:hover {
  text-decoration: none;
  color: var(--c-text);
  border-color: var(--c-line-strong);
}

.alert.is-on {
  border-color: var(--c-warn-border);
  background: var(--c-warn-wash);
  color: var(--c-attention);
}

.alert__count {
  font-family: var(--f-mono);
  font-variant-numeric: tabular-nums;
  font-weight: 500;
  font-size: var(--fs-meta);
}

.topline__spacer {
  flex: 1 1 auto;
}

.today {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  letter-spacing: var(--ls-meta);
  color: var(--c-text-mute);
  white-space: nowrap;
}

.cmd {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
  width: 232px;
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  color: var(--c-text-mute);
  font-size: var(--fs-sm);
  white-space: nowrap;
}

.cmd:hover {
  border-color: var(--c-line-strong);
  color: var(--c-text);
  background: var(--c-surface);
}

.cmd kbd {
  margin-left: auto;
  font-family: var(--f-mono);
  font-size: 10px;
  padding: 1px 4px;
  border: 1px solid var(--c-line);
  border-radius: 4px;
  background: var(--c-surface);
  color: var(--c-text-mute);
}

.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: var(--h-ctl-sm);
  border: 1px solid transparent;
  border-radius: var(--r-1);
  color: var(--c-text-dim);
}

.icon-btn:hover {
  border-color: var(--c-line);
  background: var(--c-surface-2);
  color: var(--c-text);
}

.avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: var(--r-1);
  border: 1px solid var(--c-line-strong);
  background: var(--c-surface);
  color: var(--c-text);
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  font-weight: 500;
  cursor: pointer;
}

/* ---------- 导航行：44px，IBM 标签页式 —— 激活项 2px 蓝色下划线 ---------- */
.navrow {
  display: flex;
  align-items: center;
  gap: 0;
  height: var(--h-nav);
  padding-inline: max(var(--pad-page), calc((100% - var(--w-content)) / 2 + var(--pad-page)));
}

.navrow__item {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  height: var(--h-nav);
  padding: 0 12px;
  border-radius: 0;
  border-bottom: 2px solid transparent;
  color: var(--c-text-dim);
  font-size: var(--fs-sm);
  text-decoration: none;
  white-space: nowrap;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
}

.navrow__item:hover {
  color: var(--c-text);
  text-decoration: none;
  background: var(--c-surface-2);
}

.navrow__item.is-active {
  color: var(--c-text);
  font-weight: 500;
  border-bottom-color: var(--c-accent);
  background: transparent;
}

.navrow__item.is-active::after {
  content: none;
}

.navrow__more {
  cursor: pointer;
  border: 0;
}

.navrow__caret {
  flex: none;
  color: var(--c-text-mute);
}

.navrow__spacer {
  flex: 1 1 auto;
}

.navrow__here {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  letter-spacing: var(--ls-meta);
  color: var(--c-text-mute);
  white-space: nowrap;
}

.seqhint {
  display: inline-flex;
  align-items: center;
  height: var(--h-ctl-sm);
  padding: 0 var(--sp-3);
  border: 1px solid var(--c-accent-border);
  border-radius: var(--r-1);
  background: var(--c-accent-wash);
  color: var(--c-accent);
  font-size: var(--fs-micro);
  white-space: nowrap;
}

.navrow__item:focus-visible,
.cmd:focus-visible,
.icon-btn:focus-visible,
.brand:focus-visible,
.alert:focus-visible,
.avatar:focus-visible {
  outline: 2px solid var(--c-accent);
  outline-offset: 2px;
}

.shell__main {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}

.shell.is-public {
  background: var(--c-bg);
}

@media (max-width: 1200px) {
  .today,
  .cmd__text {
    display: none;
  }

  .cmd {
    width: auto;
  }
}

@media (max-width: 900px) {
  .topline,
  .navrow {
    padding: 0 var(--pad-page-sm);
  }

  .topline {
    gap: var(--sp-3);
  }

  .tenant {
    max-width: 120px;
    padding-left: var(--sp-3);
  }
}

@media (max-width: 640px) {
  .tenant {
    display: none;
  }

  /* 顶栏只留「确认 + 计数」：完整「等你确认」在 390px 会折成两行 */
  .alert__label {
    display: none;
  }

  .alert__label-short {
    display: inline;
  }

  .cmd kbd {
    display: none;
  }
}
</style>
