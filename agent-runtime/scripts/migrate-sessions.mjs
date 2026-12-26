#!/usr/bin/env node
/**
 * 一次性迁移：把既有文件会话导入 SQLite。
 *
 * 用法：
 *   node scripts/migrate-sessions.mjs
 *   node scripts/migrate-sessions.mjs --data-dir <dir> --db <path>
 *
 * 默认读 RUOPU_DATA_DIR（或 <runtime>/data），写 <dataDir>/runtime/sessions.db。
 * 幂等：重复执行不会产生重复行，也不会改写其它租户的数据。
 */
import { join, resolve } from 'node:path'

import { config } from '../src/config.mjs'
import { migrateFilesToSqlite } from '../src/store/migrate.mjs'

function argOf(name, fallback) {
  const index = process.argv.indexOf(name)
  if (index === -1) return fallback
  return process.argv[index + 1] || fallback
}

const dataDir = resolve(argOf('--data-dir', config.dataDir))
const dbPath = resolve(argOf('--db', join(dataDir, 'runtime', 'sessions.db')))

const summary = await migrateFilesToSqlite({ dataDir, dbPath })
console.log(JSON.stringify({ data_dir: dataDir, ...summary }, null, 2))
