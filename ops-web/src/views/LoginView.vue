<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LButton from '@design/ui/LButton.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import { apiError } from '@/api/client'
import { useOpsSession } from '@/stores/session'

const route = useRoute()
const router = useRouter()
const session = useOpsSession()

const email = ref('')
const password = ref('')
const errorText = ref('')
const loading = ref(false)

async function submit() {
  if (!email.value.trim() || !password.value) {
    errorText.value = '请填写邮箱与口令'
    return
  }
  loading.value = true
  errorText.value = ''
  try {
    await session.login(email.value.trim(), password.value)
    const next = typeof route.query.next === 'string' ? route.query.next : '/tenants'
    void router.push(next)
  } catch (err) {
    errorText.value = apiError(err, '登录失败')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login">
    <section class="card glass">
      <header class="login__head">
        <p class="kicker">RUOPU OPS</p>
        <h1>平台运营台</h1>
        <p class="lede">跨租户总览、详情与停用 / 恢复。仅平台运营员可登录。</p>
      </header>

      <form class="form" @submit.prevent="submit">
        <LField label="运营员邮箱" required>
          <LInput v-model="email" type="email" placeholder="ops@company.com" autocomplete="username" />
        </LField>
        <LField label="口令" required>
          <LInput v-model="password" type="password" placeholder="••••••••" autocomplete="current-password" />
        </LField>
        <p v-if="errorText" class="error">{{ errorText }}</p>
        <LButton type="submit" variant="solid" size="lg" block :loading="loading">登录运营台</LButton>
      </form>

      <footer class="login__foot">
        <span class="state-cell"><LLamp state="off" />首次使用需先引导运营员</span>
        <p>
          在任务目录的 <code>.env</code> 中配置 <code>PLATFORM_OPERATOR_EMAIL</code> 与
          <code>PLATFORM_OPERATOR_PASSWORD</code>，后端启动时会创建内部运维租户与运营员；口令只用于建号。
        </p>
        <p class="card__link">租户端入口请使用 <a href="http://127.0.0.1:5173" target="_blank" rel="noreferrer">5173</a>。</p>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.login {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: var(--sp-8);
  background:
    radial-gradient(1000px 500px at 15% 0%, var(--c-accent-wash), transparent 60%),
    var(--c-bg);
}

.card {
  width: min(440px, 100%);
  padding: var(--sp-8);
}

.login__head {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kicker {
  font-family: var(--f-mono);
  font-size: 11px;
  font-weight: 500;
  letter-spacing: var(--ls-micro);
  color: var(--c-accent);
}

.card h1 {
  font-family: var(--f-display);
  font-size: 26px;
  font-weight: 700;
  letter-spacing: var(--ls-display);
  line-height: var(--lh-tight);
  color: var(--c-text);
}

.lede {
  font-size: var(--fs-body);
  line-height: var(--lh-snug);
  color: var(--c-text-dim);
}

.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  margin-top: var(--sp-6);
}

.error {
  padding: var(--sp-2) var(--sp-3);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  color: var(--c-fault);
  font-size: var(--fs-meta);
}

.login__foot {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  margin-top: var(--sp-6);
  padding: var(--sp-4);
  border-top: 1px solid var(--c-line);
  border-radius: 0 0 var(--r-2) var(--r-2);
  background: var(--c-surface-2);
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  line-height: var(--lh-snug);
}

.login__foot code {
  color: var(--c-text-dim);
}

.login__foot .state-cell {
  font-size: var(--fs-micro);
}

.card__link a {
  color: var(--c-accent);
}
</style>
