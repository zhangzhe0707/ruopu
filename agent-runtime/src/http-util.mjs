/** 极简 HTTP 工具：JSON 响应、请求体解析、SSE 写入。 */

export function sendJson(res, status, body) {
  const payload = JSON.stringify(body)
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload),
  })
  res.end(payload)
}

export function sendError(res, status, message, code = 'runtime_error') {
  sendJson(res, status, { error: { code, message } })
}

export async function readJson(req, limitBytes = 2 * 1024 * 1024) {
  const chunks = []
  let size = 0
  for await (const chunk of req) {
    size += chunk.length
    if (size > limitBytes) throw new Error('请求体过大')
    chunks.push(chunk)
  }
  if (!chunks.length) return {}
  const text = Buffer.concat(chunks).toString('utf8').trim()
  if (!text) return {}
  return JSON.parse(text)
}

export function openSse(res) {
  res.writeHead(200, {
    'content-type': 'text/event-stream; charset=utf-8',
    'cache-control': 'no-cache, no-transform',
    connection: 'keep-alive',
    'x-accel-buffering': 'no',
  })
  return {
    event(name, data) {
      res.write(`event: ${name}\n`)
      res.write(`data: ${JSON.stringify(data)}\n\n`)
    },
    close() {
      res.end()
    },
  }
}

