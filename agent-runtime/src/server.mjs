/**
 * 进程入口：构建按租户分池的运行时管理器，再监听 HTTP。
 *
 * 这里不再创建任何全局 Context / LlmRuntime：每个租户的实例由 runtime-manager
 * 懒创建，进程内只保留一份模块代码（ESM 缓存），因此隔离几乎没有内存边际成本。
 */
import { createServer } from 'node:http'

import { config } from './config.mjs'
import { RuntimeManager } from './runtime-manager.mjs'
import { createRuntime } from './router.mjs'
import { collectVersions } from './versions.mjs'

export async function start() {
  const { core, versions } = await collectVersions()

  const manager = new RuntimeManager({ max: config.maxTenants })
  const runtime = createRuntime({ manager, versions })
  const server = createServer((req, res) => {
    runtime.handle(req, res)
  })

  await new Promise((resolve) => server.listen(config.port, config.host, resolve))
  console.log(
    `[ruopu-runtime] 监听 http://${config.host}:${config.port} | kernel=dsh@${core} | provider=${config.provider} | model=${config.model} | gateway=${config.gatewayUrl} | 租户运行时常驻上限=${config.maxTenants}`,
  )
  return { server, manager }
}
