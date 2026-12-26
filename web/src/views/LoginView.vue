<script setup lang="ts">
/**
 * 登录入口，三种形态共用：
 *   login    已有账号登录
 *   register SaaS 自助开通（仅 saas 且允许自助开通时出现）
 *   setup    私有化首次初始化（仅 private 且系统内还没有任何账号时出现）
 *
 * setup 是这次补上的：此前私有化部署装完只能 curl `/api/auth/bootstrap` 建首个账号，
 * 浏览器里无从下手，「一条命令部署」在最后一步断掉。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LButton from '@design/ui/LButton.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LSegmented from '@design/ui/LSegmented.vue'
import LTag from '@design/ui/LTag.vue'
import LLamp from '@design/ui/LLamp.vue'
import { client, apiError } from '@/api/client'
import { notify } from '@design/lib/toast'
import { useSession } from '@/stores/session'

type Mode = 'login' | 'register' | 'setup'

interface MetaInfo {
  sales_mode?: string
  self_signup?: boolean
  initialized?: boolean
}

const route = useRoute()
const router = useRouter()
const session = useSession()

const mode = ref<Mode>('login')
const busy = ref(false)
const error = ref('')
const meta = ref<MetaInfo | null>(null)

const form = reactive({
  email: '',
  password: '',
  confirm: '',
  display_name: '',
  tenant_name: '',
})

const isPrivate = computed(() => meta.value?.sales_mode === 'private')
/** 私有化且系统内还没有账号：必须先初始化，否则无账号可登 */
const needsSetup = computed(() => isPrivate.value && meta.value?.initialized === false)

const modes = computed(() =>
  isPrivate.value
    ? [{ label: '登录', value: 'login' }]
    : [
        { label: '登录', value: 'login' },
        { label: '开通租户', value: 'register' },
      ],
)

const title = computed(() => {
  if (mode.value === 'setup') return '初始化部署'
  return mode.value === 'login' ? '登录控制台' : '开通新租户'
})

const desc = computed(() => {
  if (mode.value === 'setup') {
    return '创建第一个管理员与团队。这是一次性操作，完成后入口自动关闭。'
  }
  if (mode.value === 'login') {
    return isPrivate.value
      ? '使用管理员或成员账号登录，令牌保存在本机浏览器。'
      : '使用工作邮箱登录，令牌保存在本机浏览器。'
  }
  return '创建租户与所有者账号，随后即可邀请成员。'
})

onMounted(async () => {
  try {
    const { data } = await client.get<MetaInfo>('/meta')
    meta.value = data
  } catch {
    // /meta 失败不阻断登录：退回 /health 只为取形态，初始化与否按「已初始化」处理
    try {
      const { data } = await client.get<MetaInfo>('/health')
      meta.value = { ...data, initialized: true }
    } catch {
      meta.value = null
    }
  }
  if (needsSetup.value) mode.value = 'setup'
  else if (isPrivate.value) mode.value = 'login'
})

async function submit() {
  error.value = ''
  if (!form.email.trim() || !form.password) {
    error.value = '请填写邮箱与密码'
    return
  }
  if (mode.value === 'setup') {
    if (form.password.length < 8) {
      error.value = '密码至少 8 位'
      return
    }
    if (form.password !== form.confirm) {
      error.value = '两次输入的密码不一致'
      return
    }
    if (!form.tenant_name.trim()) {
      error.value = '请填写团队名称'
      return
    }
  }
  if (mode.value === 'register' && !form.tenant_name.trim()) {
    error.value = '请填写租户名称'
    return
  }

  busy.value = true
  try {
    if (mode.value === 'login') {
      await session.login(form.email.trim(), form.password)
    } else if (mode.value === 'register') {
      await session.register({
        email: form.email.trim(),
        password: form.password,
        display_name: form.display_name.trim() || form.email.split('@')[0],
        tenant_name: form.tenant_name.trim(),
      })
    } else {
      await session.bootstrap({
        email: form.email.trim(),
        password: form.password,
        display_name: form.display_name.trim() || form.email.split('@')[0],
        tenant_name: form.tenant_name.trim(),
      })
    }
    notify.ok(mode.value === 'login' ? '已登录' : mode.value === 'setup' ? '初始化完成' : '租户已开通')
    const next = typeof route.query.next === 'string' ? route.query.next : '/'
    await router.replace(next)
  } catch (err) {
    error.value = apiError(
      err,
      mode.value === 'login' ? '登录失败' : mode.value === 'setup' ? '初始化失败' : '开通失败',
    )
    // 初始化失败最常见的原因是「已被别人初始化过」：重新读一次状态，
    // 让页面自动从初始化表单切回登录，而不是让用户对着一个必然失败的按钮点。
    if (mode.value === 'setup') {
      try {
        const { data } = await client.get<MetaInfo>('/meta')
        meta.value = data
        if (data.initialized) mode.value = 'login'
      } catch {
        /* 保持当前状态 */
      }
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="gate">
    <div class="gate__aside">
      <span class="gate__glyph" aria-hidden="true">▚</span>
      <p class="gate__wordmark">RUOPU</p>
      <p class="gate__tagline">{{ isPrivate ? '企业内部 Agent 平台' : '多租户企业 Agent 平台' }}</p>
      <dl class="gate__facts">
        <div>
          <dt class="meta">内核</dt>
          <dd>DeepSeek Harness</dd>
        </div>
        <div>
          <dt class="meta">隔离</dt>
          <dd>{{ isPrivate ? '单实例私有化部署' : '共享库 + 租户强制过滤' }}</dd>
        </div>
        <div>
          <dt class="meta">形态</dt>
          <dd>{{ isPrivate ? '私有化单租户' : 'SaaS 多租户' }}</dd>
        </div>
      </dl>
    </div>

    <form class="gate__panel" @submit.prevent="submit">
      <header class="gate__head">
        <p class="meta">{{ mode === 'setup' ? 'SETUP' : 'ACCESS' }}</p>
        <h1 class="gate__title">{{ title }}</h1>
        <p class="gate__desc">{{ desc }}</p>
      </header>

      <LSegmented
        v-if="mode !== 'setup'"
        v-model="mode"
        :options="modes"
        class="gate__seg"
        label="登录或开通"
      />

      <div class="gate__fields">
        <LField label="邮箱" required>
          <LInput v-model="form.email" type="email" placeholder="you@company.com" autofocus />
        </LField>
        <LField
          label="密码"
          required
          :hint="mode === 'login' ? '至少 8 位，建议包含数字与符号' : '至少 8 位'"
        >
          <LInput
            v-model="form.password"
            type="password"
            placeholder="••••••••"
            :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
          />
        </LField>

        <template v-if="mode === 'setup'">
          <LField label="确认密码" required>
            <LInput v-model="form.confirm" type="password" placeholder="••••••••" autocomplete="new-password" />
          </LField>
          <LField label="团队名称" required hint="成员会看到这个名称，可在团队设置中修改">
            <LInput v-model="form.tenant_name" placeholder="例如：星河科技" />
          </LField>
          <LField label="显示名" hint="留空则取邮箱前缀">
            <LInput v-model="form.display_name" placeholder="张三" />
          </LField>
          <p class="gate__note">
            初始化会创建第一个管理员（owner）与团队。完成后本入口自动关闭，新成员由管理员在「团队设置」中添加。
          </p>
        </template>

        <template v-if="mode === 'register'">
          <LField label="租户名称" required>
            <LInput v-model="form.tenant_name" placeholder="例如：星河科技" />
          </LField>
          <LField label="显示名" hint="留空则取邮箱前缀">
            <LInput v-model="form.display_name" placeholder="张三" />
          </LField>
        </template>
      </div>

      <p v-if="error" class="gate__error" role="alert">{{ error }}</p>

      <LButton variant="solid" size="lg" block type="submit" :loading="busy">
        {{ mode === 'login' ? '登录' : mode === 'setup' ? '完成初始化' : '开通并进入' }}
      </LButton>

      <footer class="gate__foot">
        <LTag tone="neutral" mono>{{ isPrivate ? '数据不出域' : '租户隔离' }}</LTag>
        <LTag tone="neutral" mono>操作记录留痕</LTag>
        <span class="state-cell">
          <LLamp :state="needsSetup ? 'warn' : isPrivate ? 'warn' : 'ok'" />
          {{
            needsSetup
              ? '等待初始化'
              : isPrivate
                ? '已关闭自助注册'
                : '允许自助开通'
          }}
        </span>
      </footer>
    </form>
  </div>
</template>

<style scoped>
.gate {
  display: grid;
  grid-template-columns: minmax(280px, 0.9fr) minmax(340px, 1.1fr);
  min-height: 100%;
}

.gate__aside {
  display: flex;
  flex-direction: column;
  justify-content: flex-start;
  gap: var(--sp-2);
  padding: var(--sp-9) var(--sp-8);
  border-right: 1px solid var(--c-line);
  background: var(--c-void);
}

.gate__glyph {
  font-family: var(--f-mono);
  font-size: var(--fs-lead);
  color: var(--c-accent);
  line-height: 1;
}

.gate__wordmark {
  font-family: var(--f-mono);
  font-size: var(--fs-lead);
  letter-spacing: 0.28em;
  color: var(--c-text);
}

.gate__tagline {
  font-size: var(--fs-sm);
  color: var(--c-text-mute);
}

.gate__facts {
  margin-top: var(--sp-7);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  max-width: 280px;
}

.gate__facts > div {
  display: grid;
  grid-template-columns: 52px 1fr;
  gap: var(--sp-4);
  align-items: baseline;
  padding-top: var(--sp-3);
  border-top: 1px solid var(--c-line);
}

.gate__facts dd {
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.gate__panel {
  display: flex;
  flex-direction: column;
  gap: var(--sp-5);
  justify-content: center;
  padding: var(--sp-9) var(--sp-8);
  max-width: 460px;
  width: 100%;
}

.gate__title {
  font-size: var(--fs-lead);
  font-weight: 600;
  letter-spacing: var(--ls-display);
  line-height: var(--lh-tight);
}

.gate__head {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.gate__desc {
  font-size: var(--fs-sm);
  color: var(--c-text-mute);
}

.gate__seg {
  align-self: flex-start;
}

.gate__fields {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.gate__note {
  padding: var(--sp-3) var(--sp-4);
  border-left: 2px solid var(--c-warn);
  background: var(--c-warn-wash);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
  line-height: var(--lh-snug);
}

.gate__error {
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-danger);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  color: var(--c-danger);
  font-size: var(--fs-meta);
}

.gate__foot {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  padding-top: var(--sp-4);
  border-top: 1px solid var(--c-line);
}

@media (max-width: 860px) {
  .gate {
    grid-template-columns: 1fr;
  }

  .gate__aside {
    border-right: 0;
    border-bottom: 1px solid var(--c-line);
    padding: var(--sp-7) var(--sp-6);
  }

  .gate__panel {
    max-width: none;
    padding: var(--sp-7) var(--sp-6);
  }
}
</style>
