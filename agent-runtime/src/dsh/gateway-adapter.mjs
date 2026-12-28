/**
 * 平台模型适配器：继承 DSH 的 LlmAdapter，把每一轮模型调用转发给平台模型网关。
 *
 * 这样做的意义：
 * - 上游密钥只存在于 Python 网关进程，DSH 侧拿不到；
 * - 配额预检、token 计量、租户密钥解析都在网关完成；
 * - DSH 仍然是真正的内核：模型调用走它的 LlmRuntime、chunk 契约与重试语义。
 */
import { LlmAdapter } from '@deepseek-ai/dsh-llm'

export class GatewayLlmAdapter extends LlmAdapter {
  constructor(options) {
    super()
    this.gatewayUrl = options.gatewayUrl
    this.serviceToken = options.serviceToken
    this.model = options.model
    this.fetchImpl = options.fetchImpl || fetch
  }

  providerInfo(provider) {
    return {
      id: provider,
      name: 'ruopu-model-gateway',
      models: [{ id: this.model, name: this.model }],
    }
  }

  async listModels() {
    return [{ id: this.model, name: this.model }]
  }

  async *stream(options) {
    const messages = (options.messages || []).map((message) => ({
      role: message.role,
      content: typeof message.content === 'string' ? message.content : flattenContent(message.content),
    }))

    const payload = {
      messages,
      agent_key: options.agentKey || 'default',
      session_id: options.sessionId || null,
      chat_session_id: options.chatSessionId || null,
      temperature: options.temperature ?? 0.2,
    }

    const response = await this.fetchImpl(`${this.gatewayUrl}/api/internal/model/stream`, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        'x-internal-token': this.serviceToken,
        'x-tenant-id': options.tenantId || '',
        'x-user-id': options.userId || '',
      },
      body: JSON.stringify(payload),
      signal: options.signal,
    })

    if (!response.ok || !response.body) {
      const detail = await safeText(response)
      throw new Error(`模型网关返回 ${response.status}: ${detail}`)
    }

    let blockOpen = false
    let promptTokens = 0
    let completionTokens = 0
    let finished = false

    for await (const event of readNdjson(response.body)) {
      if (event.type === 'delta' && event.content) {
        if (!blockOpen) {
          blockOpen = true
          yield { type: 'block-start', index: 0, blockType: 'text' }
        }
        yield { type: 'text-delta', index: 0, text: event.content }
        continue
      }
      if (event.type === 'usage') {
        promptTokens = Number(event.prompt_tokens || 0)
        completionTokens = Number(event.completion_tokens || 0)
        continue
      }
      if (event.type === 'error') {
        throw new Error(event.message || '模型网关返回错误')
      }
      if (event.type === 'done') {
        finished = true
      }
    }

    if (!blockOpen) {
      blockOpen = true
      yield { type: 'block-start', index: 0, blockType: 'text' }
      yield { type: 'text-delta', index: 0, text: '' }
    }
    yield { type: 'block-end', index: 0, block: { type: 'text', text: '' } }
    yield {
      type: 'usage',
      usage: {
        inputTokens: promptTokens,
        outputTokens: completionTokens,
        totalTokens: promptTokens + completionTokens,
      },
    }
    yield { type: 'finish', reason: finished ? 'stop' : 'incomplete' }
  }
}

function flattenContent(content) {
  if (Array.isArray(content)) {
    return content.map((part) => (typeof part === 'string' ? part : part?.text || '')).join('')
  }
  if (content && typeof content === 'object') return String(content.text || '')
  return String(content ?? '')
}

async function safeText(response) {
  try {
    return (await response.text()).slice(0, 300)
  } catch {
    return '<无法读取响应体>'
  }
}

export async function* readNdjson(stream) {
  const decoder = new TextDecoder()
  let buffer = ''
  for await (const chunk of stream) {
    buffer += typeof chunk === 'string' ? chunk : decoder.decode(chunk, { stream: true })
    let index = buffer.indexOf('\n')
    while (index >= 0) {
      const line = buffer.slice(0, index).trim()
      buffer = buffer.slice(index + 1)
      if (line) {
        try {
          yield JSON.parse(line)
        } catch {
          // 忽略半包或非 JSON 行
        }
      }
      index = buffer.indexOf('\n')
    }
  }
  const tail = buffer.trim()
  if (tail) {
    try {
      yield JSON.parse(tail)
    } catch {
      // 忽略
    }
  }
}
