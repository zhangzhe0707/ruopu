<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import NavIcon from '@design/ui/NavIcon.vue'
import LLamp from '@design/ui/LLamp.vue'
import LToaster from '@design/ui/LToaster.vue'
import { readTheme, toggleTheme, type ThemeName } from '@design'
import { useOpsSession } from '@/stores/session'

const route = useRoute()
const router = useRouter()
const session = useOpsSession()
const theme = ref<ThemeName>(readTheme())

const isPublic = computed(() => Boolean(route.meta.public))
const pageTitle = computed(() => String(route.meta.title ?? ''))

function onTheme() {
  theme.value = toggleTheme(theme.value)
}

function logout() {
  session.logout()
  void router.push('/login')
}

onMounted(async () => {
  if (!session.authed && !isPublic.value) {
    void router.push({ name: 'login', query: { next: route.fullPath } })
  }
})
</script>

<template>
  <div class="ops" :class="{ 'is-public': isPublic }">
    <aside v-if="!isPublic" class="side">
      <RouterLink to="/tenants" class="brand">
        <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
          <rect x="0.75" y="0.75" width="22.5" height="22.5" rx="6" fill="var(--c-surface-2)" stroke="var(--c-line-strong)" />
          <path d="M7 2v20M12 2v20M17 2v20M2 7h20M2 12h20M2 17h20" stroke="var(--c-line)" stroke-width="0.7" />
          <rect x="10.4" y="10.4" width="3.2" height="3.2" rx="0.8" fill="var(--c-accent)" />
        </svg>
        <span>RUOPU <b>OPS</b></span>
      </RouterLink>
      <nav class="nav">
        <RouterLink to="/tenants" class="nav__item" active-class="is-active">
          <NavIcon name="admin" :size="18" />
          <span>租户总览</span>
        </RouterLink>
        <RouterLink to="/fde/projects" class="nav__item" active-class="is-active">
          <NavIcon name="workflows" :size="18" />
          <span>实施台账</span>
        </RouterLink>
        <RouterLink to="/fde/acceptance" class="nav__item" active-class="is-active">
          <NavIcon name="approvals" :size="18" />
          <span>验收看板</span>
        </RouterLink>
      </nav>
      <div class="side__foot">
        <span class="state-cell"><LLamp state="ok" />运营专线</span>
        <p class="side__hint">跨租户只读视图 · 实施台账仅写本域</p>
      </div>
    </aside>

    <div class="body">
      <header v-if="!isPublic" class="top">
        <div>
          <p class="top__kicker">PLATFORM OPERATIONS</p>
          <p class="top__here">{{ pageTitle }}</p>
        </div>
        <span class="top__spacer" />
        <button type="button" class="chip" @click="onTheme">
          <NavIcon :name="theme === 'dark' ? 'sun' : 'moon'" :size="16" />
          <span>{{ theme === 'dark' ? '浅色' : '深色' }}</span>
        </button>
        <span class="who">{{ session.email || '运营员' }}</span>
        <button type="button" class="chip" @click="logout">退出</button>
      </header>

      <main class="main">
        <RouterView v-slot="{ Component }">
          <component :is="Component" />
        </RouterView>
      </main>
    </div>
    <LToaster />
  </div>
</template>

<style scoped>
.ops {
  display: flex;
  height: 100%;
  background: var(--c-bg);
}

.side {
  flex: none;
  width: var(--w-sidebar);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-4) var(--sp-3);
  border-right: 1px solid var(--glass-border);
  background: var(--glass-bg);
  backdrop-filter: blur(var(--glass-blur));
  background-image: var(--glass-highlight);
}

.brand {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-2);
  color: var(--c-text);
  font-family: var(--f-display);
  font-size: 14px;
  letter-spacing: 0.14em;
  text-decoration: none;
}

.brand b {
  color: var(--c-accent);
}

.nav {
  flex: 1 1 auto;
}

.nav__item {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  height: var(--h-nav);
  padding: 0 var(--sp-3);
  border-radius: var(--r-1);
  color: var(--c-text-dim);
  font-size: var(--fs-sm);
  text-decoration: none;
}

.nav__item:hover {
  background: var(--c-surface-2);
  color: var(--c-text);
  text-decoration: none;
}

.nav__item.is-active {
  background: var(--c-accent-wash);
  color: var(--c-text);
}

.side__foot {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding-top: var(--sp-3);
  border-top: 1px solid var(--c-line);
}

.side__hint {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.body {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.top {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  height: var(--h-rail);
  padding: 0 var(--sp-6);
  border-bottom: 1px solid var(--glass-border);
  background: var(--glass-bg);
  backdrop-filter: blur(var(--glass-blur));
  position: sticky;
  top: 0;
  z-index: 10;
}

.top__kicker {
  font-family: var(--f-mono);
  font-size: 10px;
  letter-spacing: var(--ls-micro);
  color: var(--c-text-mute);
}

.top__here {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--c-text);
  white-space: nowrap;
}

.top__spacer {
  flex: 1 1 auto;
}

.chip {
  display: inline-flex;
  align-items: center;
  flex: none;
  gap: var(--sp-2);
  height: var(--h-ctl);
  padding: 0 var(--sp-3);
  border: 1px solid var(--c-line);
  border-radius: var(--r-1);
  background: var(--c-surface-2);
  color: var(--c-text-dim);
  font-size: var(--fs-meta);
  white-space: nowrap;
}

.chip:hover {
  border-color: var(--c-accent);
  color: var(--c-text);
}

.who {
  font-family: var(--f-mono);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.main {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}

.ops.is-public {
  display: block;
}

@media (max-width: 1100px) {
  .side {
    width: var(--w-sidebar-collapsed);
    padding-inline: var(--sp-2);
  }
  .brand span,
  .nav__item span,
  .side__foot {
    display: none;
  }
  .nav__item {
    justify-content: center;
  }
}

@media (max-width: 700px) {
  .top {
    gap: var(--sp-2);
    padding: 0 var(--sp-4);
  }

  .top__kicker,
  .who {
    display: none;
  }
}
</style>
