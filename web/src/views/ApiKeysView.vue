<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import LAsyncState from '@design/ui/LAsyncState.vue'
import LButton from '@design/ui/LButton.vue'
import LDialog from '@design/ui/LDialog.vue'
import LEmpty from '@design/ui/LEmpty.vue'
import LField from '@design/ui/LField.vue'
import LInput from '@design/ui/LInput.vue'
import LLamp from '@design/ui/LLamp.vue'
import LTable from '@design/ui/LTable.vue'
import { client, apiError } from '@/api/client'
import { flagsFrom } from '@/lib/asyncState'
import { useForm } from '@/lib/form'
import { notify } from '@design/lib/toast'
import { when } from '@/lib/format'

interface ApiKeyRow {
  id: string
  name: string
  prefix: string
  created_at: string
  last_used_at: string | null
  revoked: boolean
}

const rows = ref<ApiKeyRow[]>([])
const loading = ref(true)
const errorText = ref('')
const unknownError = ref(false)
const createOpen = ref(false)
const creating = ref(false)
const name = ref('')
const secret = ref('')
const revoking = ref('')
const keyForm = useForm()

const columns = [
  { key: 'name', title: '名称' },
  { key: 'prefix', title: '前缀', width: '120px', mono: true },
  { key: 'created_at', title: '创建', width: '150px', mono: true },
  { key: 'last_used_at', title: '最后使用', width: '150px', mono: true },
  { key: 'status', title: '状态', width: '110px' },
  { key: 'actions', title: '', width: '96px', align: 'right' as const },
]

const activeCount = computed(() => rows.value.filter((row) => !row.revoked).length)

async function load() {
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await client.get<ApiKeyRow[]>('/auth/api-keys')
    rows.value = data
  } catch (err) {
    const flags = flagsFrom(err, '密钥列表读取失败')
    errorText.value = flags.error
    unknownError.value = flags.unknown
  } finally {
    loading.value = false
  }
}

async function create() {
  if (
    !keyForm.check(
      { name: name.value },
      { name: [{ kind: 'required', label: '密钥名称' }, { kind: 'length', max: 120 }] },
    )
  ) {
    return
  }
  creating.value = true
  try {
    const { data } = await client.post<{ secret: string }>('/auth/api-keys', { name: name.value.trim() })
    secret.value = data.secret
    name.value = ''
    keyForm.clear()
    createOpen.value = false
    notify.ok('密钥已签发，明文仅显示这一次')
    await load()
  } catch (err) {
    if (!keyForm.accept(err)) notify.error(apiError(err, '签发失败'))
  } finally {
    creating.value = false
  }
}

async function revoke(row: ApiKeyRow) {
  revoking.value = row.id
  try {
    await client.post(`/auth/api-keys/${row.id}/revoke`)
    notify.ok(`已停用「${row.name}」`)
    await load()
  } catch (err) {
    notify.error(apiError(err, '停用失败'))
  } finally {
    revoking.value = ''
  }
}

async function copySecret() {
  try {
    await navigator.clipboard.writeText(secret.value)
    notify.ok('已复制')
  } catch {
    notify.error('复制失败，请手动选中文本')
  }
}

onMounted(load)
</script>

<template>
  <div class="view">
    <div class="view-body">
      <PageHeader
        kicker="ACCESS KEYS"
        title="接入密钥"
        description="把 Agent 接进自有系统时使用。明文只在签发时返回一次，之后只能看到前缀与最后使用时间。"
      >
        <template #actions>
          <LButton size="sm" variant="ghost" @click="load">刷新</LButton>
          <LButton size="sm" variant="solid" @click="createOpen = true">签发密钥</LButton>
        </template>
        <template #meta>
          <span class="state-cell"><LLamp :state="activeCount ? 'ok' : 'off'" />{{ activeCount }} 个可用</span>
          <span class="meta">共 {{ rows.length }} 个</span>
        </template>
      </PageHeader>

      <LAsyncState
        v-if="loading || Boolean(errorText) || unknownError"
        :loading="loading"
        :error="errorText"
        :unknown="unknownError"
        :rows="4"
        context="ApiKeys"
        @retry="load"
        @refresh="load"
      />

      <section v-if="secret" class="secret surface">
        <header class="secret__head">
          <span class="state-cell"><LLamp state="warn" /><b>仅此一次</b></span>
          <LButton size="sm" variant="plain" @click="copySecret">复制</LButton>
        </header>
        <code class="secret__value">{{ secret }}</code>
        <p class="secret__hint">
          关闭这条提示后将无法再次查看明文。若遗失，请停用后重新签发。
        </p>
        <LButton size="sm" variant="ghost" @click="secret = ''">我已保存，关闭</LButton>
      </section>

      <template v-if="!loading && !errorText && !unknownError">
        <LEmpty
          v-if="rows.length === 0"
          title="还没有接入密钥"
          hint="签发一把密钥，就能用 X-API-Key 头把自有系统接到平台。"
        />
        <div v-if="rows.length === 0" class="empty-action">
          <LButton variant="solid" size="sm" @click="createOpen = true">签发第一把密钥</LButton>
        </div>
        <LTable label="接入密钥" v-else :columns="columns" :rows="rows as unknown as Record<string, unknown>[]">
          <template #cell-prefix="{ row }">
            <span class="is-mono">{{ (row as unknown as ApiKeyRow).prefix }}…</span>
          </template>
          <template #cell-created_at="{ row }">{{ when((row as unknown as ApiKeyRow).created_at) }}</template>
          <template #cell-last_used_at="{ row }">
            {{ (row as unknown as ApiKeyRow).last_used_at ? when((row as unknown as ApiKeyRow).last_used_at as string) : '从未使用' }}
          </template>
          <template #cell-status="{ row }">
            <span class="state-cell">
              <LLamp :state="(row as unknown as ApiKeyRow).revoked ? 'off' : 'ok'" />
              {{ (row as unknown as ApiKeyRow).revoked ? '已停用' : '可用' }}
            </span>
          </template>
          <template #cell-actions="{ row }">
            <LButton
              size="sm"
              variant="plain"
              :disabled="(row as unknown as ApiKeyRow).revoked || revoking === (row as unknown as ApiKeyRow).id"
              @click="revoke(row as unknown as ApiKeyRow)"
            >
              {{ (row as unknown as ApiKeyRow).revoked ? '已停用' : '停用' }}
            </LButton>
          </template>
        </LTable>
      </template>
    </div>

    <LDialog v-model="createOpen" title="签发接入密钥" description="名称用于区分用途，例如「CI 流水线」或「客服机器人」。">
      <LField label="密钥名称" name="name" :error="keyForm.errors.name" required>
        <LInput v-model="name" placeholder="例如 CI 流水线" />
      </LField>
      <template #footer>
        <LButton variant="ghost" @click="createOpen = false">取消</LButton>
        <LButton variant="solid" :loading="creating" @click="create">签发</LButton>
      </template>
    </LDialog>
  </div>
</template>

<style scoped>
.alert {
  margin-bottom: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--r-1);
  background: var(--c-danger-wash);
  font-size: var(--fs-meta);
}

.secret {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  margin-bottom: var(--sp-4);
  padding: var(--sp-5);
  border-color: var(--c-warn-border);
}

.secret__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
}

.secret__value {
  display: block;
  padding: var(--sp-3) var(--sp-4);
  border-radius: var(--r-1);
  background: var(--c-sunken);
  border: 1px solid var(--c-line);
  font-family: var(--f-mono);
  font-size: var(--fs-sm);
  color: var(--c-text);
  word-break: break-all;
}

.secret__hint {
  font-size: var(--fs-meta);
  color: var(--c-text-mute);
}

.empty-action {
  display: flex;
  justify-content: center;
  margin-top: calc(-1 * var(--sp-3));
}
</style>
