import { start } from './server.mjs'
import { collectVersions } from './versions.mjs'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'

import { config } from './config.mjs'

const { core } = await collectVersions()
console.log(`[ruopu-runtime] DSH resolved version: ${core ?? 'MISSING'}`)
if (!core) {
  console.error('[ruopu-runtime] 未找到 @deepseek-ai/dsh，请先执行 npm install')
  process.exit(1)
}

// 服务令牌：优先用环境变量，其次复用平台写入的 data/.internal_token
if (!config.serviceToken) {
  try {
    config.serviceToken = (await readFile(join(config.dataDir, '.internal_token'), 'utf8')).trim()
    console.log('[ruopu-runtime] 已从 data/.internal_token 读取服务令牌')
  } catch {
    console.warn('[ruopu-runtime] 未配置 INTERNAL_SERVICE_TOKEN，所有接口将返回 401')
  }
}

start()
