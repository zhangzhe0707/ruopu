/**
 * 一轮 Agent 执行：由 DSH 的 LlmRuntime 驱动，本模块只负责组装上下文与消费 chunk。
 *
 * 这里没有 spawn 任何 dsh CLI，也没有拼接子进程 stdout —— 模型调用直接走
 * DSH 的 llm.stream()，chunk 形状、usage 与 finish 语义都由 DSH 定义。
 */
import { config } from './config.mjs'

/**
 * 组装请求消息。
 *
 * DSH 的 LlmRuntime 只放行 user / system 消息：带 `assistant` 的历史会被内核
 * 直接短路（只回 finish）。原因是可信的助手回合必须来自 DSH 自己的会话日志，
 * 外部拼装的 assistant 消息不可信。因此这里不伪造 assistant 消息，而是把此前
 * 回合转成系统提示里的转录段落，当前输入作为唯一的 user 消息发送。
 *
 * 这样多轮上下文仍然有效，同时不会让内核收到来路不明的历史。
 */
export function buildMessages(session, input) {
  const transcript = (session.messages || [])
    .filter((message) => message.role === 'user' || message.role === 'assistant')
    .slice(-config.maxHistoryMessages)
    .map((message) => `${message.role === 'user' ? '用户' : '助手'}：${message.content}`)
    .join('\n')

  const system = transcript
    ? `${config.systemPrompt}\n\n以下是本次会话此前的对话记录，供你参考上下文：\n${transcript}`
    : config.systemPrompt

  return [
    { role: 'system', content: system },
    { role: 'user', content: input },
  ]
}

export async function runTurn({ llm, session, input, tools = [], signal, onDelta, chatSessionId = '' }) {
  const messages = buildMessages(session, input)
  const startedAt = Date.now()
  let reply = ''
  let usage = { inputTokens: 0, outputTokens: 0, totalTokens: 0 }
  let finishReason = 'stop'

  const stream = llm.stream({
    provider: config.provider,
    model: config.model,
    messages,
    tools: tools.length ? tools : undefined,
    signal,
    tenantId: session.tenant_id,
    userId: session.user_id,
    agentKey: session.agent_key,
    sessionId: session.id,
    // 平台任务号：模型网关据此把用量归集到任务，不混用运行时自己的会话号
    chatSessionId,
  })

  for await (const chunk of stream) {
    if (chunk.type === 'text-delta') {
      reply += chunk.text
      if (onDelta) onDelta(chunk.text)
      continue
    }
    if (chunk.type === 'usage') {
      usage = {
        inputTokens: Number(chunk.usage?.inputTokens || 0),
        outputTokens: Number(chunk.usage?.outputTokens || 0),
        totalTokens: Number(chunk.usage?.totalTokens || 0),
      }
      continue
    }
    if (chunk.type === 'finish') {
      finishReason = chunk.reason || 'stop'
    }
  }

  return { reply, usage, finishReason, latencyMs: Date.now() - startedAt, messages }
}
