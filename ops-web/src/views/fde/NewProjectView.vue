<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import LButton from '@design/ui/LButton.vue'
import LInput from '@design/ui/LInput.vue'
import { apiError } from '@/api/client'
import { createProject, issueToken } from '@/api/fde'
import { firstCommand, type FdeProject } from '@/lib/fde'

const router = useRouter()
const form = reactive({
  code: '',
  customer_name: '',
  mode: 'private',
  owner: '',
  target_host: '',
  note: '',
})
const creating = ref(false)
const errorText = ref('')
const project = ref<FdeProject | null>(null)
const token = ref<{ plaintext: string; first_command: string; notice: string } | null>(null)
const issuing = ref(false)

const codeValid = computed(() => /^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$/.test(form.code.trim()))
const canCreate = computed(() => codeValid.value && form.customer_name.trim().length > 0)
const command = computed(() => project.value ? firstCommand(project.value.code) : '')

async function submit() {
  creating.value = true
  errorText.value = ''
  try {
    const data = await createProject({
      code: form.code.trim(),
      customer_name: form.customer_name.trim(),
      mode: form.mode,
      owner: form.owner.trim(),
      target_host: form.target_host.trim(),
      note: form.note.trim(),
    })
    project.value = data.project
  } catch (err) {
    errorText.value = apiError(err, '创建项目失败')
  } finally {
    creating.value = false
  }
}

async function issue() {
  if (!project.value) return
  issuing.value = true
  errorText.value = ''
  try {
    token.value = await issueToken(project.value.id, {
      name: '现场实施',
      scopes: 'runs:write,evidence:write',
      expires_in_days: 30,
    })
  } catch (err) {
    errorText.value = apiError(err, '签发令牌失败')
  } finally {
    issuing.value = false
  }
}

function copy(text: string) {
  void navigator.clipboard?.writeText(text)
}
</script>

<template>
  <div class="fde">
    <header class="head">
      <div>
        <button type="button" class="back" @click="router.push({ name: 'fde-projects' })">← 实施台账</button>
        <h1 class="head__title">新建实施项目</h1>
        <p class="head__lede">
          建好台账后会签发一枚实施令牌：它只在本项目范围内有效，可随时吊销。明文只出现一次，请当场配置到目标机。
        </p>
      </div>
    </header>

    <p v-if="errorText" class="error">{{ errorText }}</p>

    <section v-if="!project" class="panel">
      <div class="grid">
        <label class="field">
          <span>项目编号</span>
          <LInput v-model="form.code" placeholder="ACME-01" mono :invalid="Boolean(form.code) && !codeValid" />
          <em class="field__hint">2–32 位字母数字，用于台账与 CLI 命令</em>
        </label>
        <label class="field">
          <span>客户名称</span>
          <LInput v-model="form.customer_name" placeholder="某某集团" />
        </label>
        <label class="field">
          <span>交付形态</span>
          <select v-model="form.mode" class="select">
            <option value="private">私有化（客户机器）</option>
            <option value="saas">SaaS（多租户）</option>
          </select>
        </label>
        <label class="field">
          <span>负责人</span>
          <LInput v-model="form.owner" placeholder="FDE 姓名" />
        </label>
        <label class="field">
          <span>目标机</span>
          <LInput v-model="form.target_host" placeholder="10.0.0.12 或 agent.corp.local" />
        </label>
        <label class="field">
          <span>备注</span>
          <LInput v-model="form.note" placeholder="网络限制、窗口期等" />
        </label>
      </div>
      <div class="actions">
        <LButton variant="ghost" @click="router.push({ name: 'fde-projects' })">取消</LButton>
        <LButton variant="solid" :disabled="!canCreate" :loading="creating" @click="submit">创建并签发令牌</LButton>
      </div>
    </section>

    <section v-else class="panel">
      <h3 class="panel__title">项目已创建 · {{ project.code }}</h3>
      <p class="hint">下一步：签发实施令牌，然后在目标机上按顺序执行下面的命令。</p>
      <div class="actions">
        <LButton variant="solid" :loading="issuing" @click="issue">签发实施令牌</LButton>
        <LButton variant="outline" @click="router.push({ name: 'fde-project', params: { id: project.id } })">
          打开项目详情
        </LButton>
      </div>

      <div v-if="token" class="issued">
        <p class="issued__warn">令牌明文只显示这一次。</p>
        <code class="issued__code">{{ token.plaintext }}</code>
        <LButton variant="outline" size="sm" @click="copy(token.plaintext)">复制令牌</LButton>
        <p class="hint">首条命令（把令牌写进目标机的环境变量后执行）：</p>
        <code class="issued__code">{{ token.first_command }}</code>
        <code class="issued__code">{{ command }}</code>
      </div>
    </section>
  </div>
</template>

<style scoped>
.fde {
  padding: var(--sp-6);
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}

.back {
  border: 0;
  background: none;
  color: var(--c-text-mute);
  font-size: var(--fs-meta);
  padding: 0;
}

.head__title {
  margin-top: var(--sp-2);
  font-family: var(--f-display);
  font-size: var(--fs-display);
}

.head__lede {
  margin-top: var(--sp-2);
  max-width: 66ch;
  font-size: var(--fs-sm);
  color: var(--c-text-dim);
}

.panel {
  border: 1px solid var(--c-line);
  background: var(--c-surface);
  padding: var(--sp-4);
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: var(--sp-3);
}

.field {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  font-size: var(--fs-meta);
  color: var(--c-text-dim);
}

.field__hint {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
  font-style: normal;
}

.select {
  height: var(--h-ctl);
  border: 1px solid var(--c-line);
  background: var(--c-surface-2);
  color: var(--c-text);
  padding: 0 var(--sp-2);
}

.actions {
  display: flex;
  gap: var(--sp-2);
  margin-top: var(--sp-4);
}

.panel__title {
  font-family: var(--f-display);
  font-size: var(--fs-sm);
  margin-bottom: var(--sp-2);
}

.hint {
  font-size: var(--fs-micro);
  color: var(--c-text-mute);
}

.issued {
  margin-top: var(--sp-4);
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.issued__warn {
  font-size: var(--fs-micro);
  color: var(--c-warn);
}

.issued__code {
  display: block;
  padding: var(--sp-2);
  background: var(--c-surface-2);
  border: 1px solid var(--c-line);
  font-family: var(--f-mono);
  font-size: var(--fs-micro);
  word-break: break-all;
}

.error {
  color: var(--c-danger);
  font-size: var(--fs-sm);
}
</style>
