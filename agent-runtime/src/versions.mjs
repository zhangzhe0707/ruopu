/**
 * 读取实际安装的 DSH 包版本。
 * 版本以 lockfile 解析结果为准，供 /health 与交付文档记录，避免"代码写的版本"和"实际跑的版本"脱节。
 */
import { createRequire } from 'node:module'
import { readFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
export const runtimeRoot = join(here, '..')
const require = createRequire(join(runtimeRoot, 'package.json'))

export const DSH_PACKAGES = [
  '@deepseek-ai/dsh',
  '@deepseek-ai/dsh-agent',
  '@deepseek-ai/dsh-llm',
  '@deepseek-ai/dsh-scope',
  '@deepseek-ai/dsh-session',
  '@deepseek-ai/dsh-skill',
  '@deepseek-ai/dsh-user-approval'
]

export async function readPackageVersion(name) {
  try {
    const pkgPath = require.resolve(`${name}/package.json`)
    const raw = await readFile(pkgPath, 'utf8')
    return JSON.parse(raw).version ?? null
  } catch {
    return null
  }
}

export async function collectVersions() {
  const entries = await Promise.all(
    DSH_PACKAGES.map(async (name) => [name, await readPackageVersion(name)])
  )
  const versions = Object.fromEntries(entries)
  let lockfile = null
  try {
    const raw = await readFile(join(runtimeRoot, 'package-lock.json'), 'utf8')
    const parsed = JSON.parse(raw)
    lockfile = parsed.packages?.['node_modules/@deepseek-ai/dsh']?.version ?? null
  } catch {
    lockfile = null
  }
  return { core: versions['@deepseek-ai/dsh'], versions, lockfile }
}

