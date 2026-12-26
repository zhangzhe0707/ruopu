/**
 * 一次性迁移：把既有文件会话导入 SQLite。
 *
 * 幂等：同一会话重复导入走 upsert，结果一致。
 * 只导入 payload 合法且带有 id/tenant_id 的文件；损坏或缺少租户字段的跳过并计数。
 */
import { readdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'

import { createSqliteStore } from './sqlite-store.mjs'

export async function migrateFilesToSqlite({ dataDir, dbPath }) {
  const root = join(dataDir, 'runtime')
  const store = createSqliteStore({ dbPath })
  const summary = { scanned: 0, imported: 0, skipped: 0, tenants: new Set(), failures: [] }

  let tenantDirs = []
  try {
    tenantDirs = await readdir(root, { withFileTypes: true })
  } catch {
    tenantDirs = []
  }

  try {
    for (const tenantEntry of tenantDirs) {
      if (!tenantEntry.isDirectory()) continue
      const tenantDir = join(root, tenantEntry.name)
      const userDirs = await readdir(tenantDir, { withFileTypes: true }).catch(() => [])
      for (const userEntry of userDirs) {
        if (!userEntry.isDirectory()) continue
        const userDir = join(tenantDir, userEntry.name)
        const files = await readdir(userDir).catch(() => [])
        for (const file of files) {
          if (!file.endsWith('.json')) continue
          summary.scanned += 1
          const path = join(userDir, file)
          try {
            const session = JSON.parse(await readFile(path, 'utf8'))
            if (!session?.id || !session?.tenant_id) {
              summary.skipped += 1
              summary.failures.push(`${file}: 缺少 id 或 tenant_id`)
              continue
            }
            // 以目录为准校正归属，避免文件内容被挪动后误归到别的租户
            session.tenant_id = tenantEntry.name
            session.user_id = userEntry.name === 'unknown-user' ? session.user_id || '' : userEntry.name
            await store.persist(session)
            summary.imported += 1
            summary.tenants.add(session.tenant_id)
          } catch (error) {
            summary.skipped += 1
            summary.failures.push(`${file}: ${error.message}`)
          }
        }
      }
    }
  } finally {
    await store.close()
  }

  return {
    scanned: summary.scanned,
    imported: summary.imported,
    skipped: summary.skipped,
    tenants: summary.tenants.size,
    failures: summary.failures.slice(0, 20),
    dbPath,
  }
}
