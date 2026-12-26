#!/usr/bin/env node
/**
 * 数字漂移门禁：把「接口数、表数、页面数、构件数、用例数」交给脚本数。
 *
 * 为什么需要：README 与自测报告里的数字是人写的，改完代码忘了改文档，
 * 客户对账时第一眼就发现「写 277 个接口，实测 295」——这类错误杀伤力比
 * 功能缺失还大，因为它让人怀疑所有其它数字。
 *
 * 用法：
 *   node scripts/gen_facts.mjs            # 写出 docs/project-facts.md
 *   node scripts/gen_facts.mjs --check    # 只校验，不一致时退出 1
 *
 * 校验口径：以源码扫描为准，比对两处：
 *   1. docs/project-facts.md 里记录的数字（生成物自身）；
 *   2. README.md 里「前端 | 租户端 N 个页面 / M 条业务路由；…」这一行的三个数。
 * 其它文档不做逐字比对——它们各自写各轮实测值，混在一起反而误导。
 */
import { readFileSync, readdirSync, statSync, writeFileSync, existsSync, mkdirSync } from 'node:fs'
import { join, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const args = process.argv.slice(2)
const checkOnly = args.includes('--check')

function walk(dir, filter, out = []) {
  if (!existsSync(dir)) return out
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    const info = statSync(full)
    if (info.isDirectory()) walk(full, filter, out)
    else if (filter(full)) out.push(full)
  }
  return out
}

function countMatches(files, pattern) {
  let total = 0
  for (const file of files) {
    const text = readFileSync(file, 'utf8')
    total += (text.match(pattern) || []).length
  }
  return total
}

const backendModels = walk(join(ROOT, 'backend/app/models'), (f) => f.endsWith('.py'))
const backendRoutes = walk(join(ROOT, 'backend/app/api/routes'), (f) => f.endsWith('.py'))
const views = walk(join(ROOT, 'web/src/views'), (f) => f.endsWith('.vue'))
const components = walk(join(ROOT, 'design/ui'), (f) => f.endsWith('.vue'))
const specs = walk(join(ROOT, 'web/src'), (f) => f.endsWith('.spec.ts'))
const opsViews = walk(join(ROOT, 'ops-web/src'), (f) => f.endsWith('.vue'))
const routerFile = join(ROOT, 'web/src/router/index.ts')

const facts = {
  tables: countMatches(backendModels, /__tablename__\s*=/g),
  endpoints: countMatches(backendRoutes, /@router\.(get|post|put|patch|delete)\(/g),
  views: views.length,
  routes: existsSync(routerFile)
    ? (readFileSync(routerFile, 'utf8').match(/^\s*name: '/gm) || []).length
    : 0,
  components: components.length,
  specFiles: specs.length,
  // 只认行首的 it()/test()：正则的 `.test(...)`、字符串里的 "it(" 都不是用例，
  // 按 \b 匹配会把它们算进去，导致静态计数比 vitest 实际执行数多。
  frontendCases: countMatches(specs, /(?:^|\n)[ \t]*(?:it|test)\(/g),
  opsViews: opsViews.length,
}

const lines = [
  '# 工程事实（脚本生成，勿手改）',
  '',
  '由 `node scripts/gen_facts.mjs` 生成；`--check` 模式会在数字不一致时失败。',
  '',
  '| 项 | 数值 | 计数方式 |',
  '| --- | --- | --- |',
  `| 数据表 | ${facts.tables} | \`backend/app/models\` 的 \`__tablename__\` |`,
  `| 后端接口 | ${facts.endpoints} | \`backend/app/api/routes\` 的路由装饰器 |`,
  `| 租户端页面 | ${facts.views} | \`web/src/views/*.vue\` |`,
  `| 业务路由 | ${facts.routes} | \`web/src/router/index.ts\` 的 \`name:\` |`,
  `| 共享构件 | ${facts.components} | \`design/ui/*.vue\` |`,
  `| 前端测试文件 | ${facts.specFiles} | \`web/src/**/*.spec.ts\` |`,
  `| 前端用例 | ${facts.frontendCases} | 上述文件里的 \`it()\` / \`test()\` |`,
  `| 运营台页面 | ${facts.opsViews} | \`ops-web/src/**/*.vue\` |`,
  '',
]

const target = join(ROOT, 'docs/project-facts.md')
const body = lines.join('\n')

if (checkOnly) {
  const problems = []
  if (!existsSync(target)) {
    problems.push('docs/project-facts.md 不存在，先跑一次 node scripts/gen_facts.mjs')
  } else {
    const saved = readFileSync(target, 'utf8')
    if (saved.trim() !== body.trim()) {
      problems.push('docs/project-facts.md 与源码不一致，跑一次 node scripts/gen_facts.mjs 更新')
    }
  }

  const readme = readFileSync(join(ROOT, 'README.md'), 'utf8')
  const line = readme.split('\n').find((row) => row.includes('个页面 /') && row.includes('个构件'))
  if (line) {
    const match = line.match(/(\d+) 个页面 \/ (\d+) 条业务路由.*?(\d+) 个构件/)
    if (match) {
      const [, pages, routes, comps] = match
      if (Number(pages) !== facts.views) {
        problems.push(`README 页面数 ${pages} ≠ 源码 ${facts.views}`)
      }
      if (Number(routes) !== facts.routes) {
        problems.push(`README 业务路由数 ${routes} ≠ 源码 ${facts.routes}`)
      }
      if (Number(comps) !== facts.components) {
        problems.push(`README 构件数 ${comps} ≠ 源码 ${facts.components}`)
      }
    }
    const testLine = line.match(/(\d+) 个测试文件 \/ (\d+) 项用例/)
    if (testLine) {
      if (Number(testLine[1]) !== facts.specFiles) {
        problems.push(`README 测试文件数 ${testLine[1]} ≠ 源码 ${facts.specFiles}`)
      }
      if (Number(testLine[2]) !== facts.frontendCases) {
        problems.push(`README 用例数 ${testLine[2]} ≠ 源码 ${facts.frontendCases}`)
      }
    }
  } else {
    problems.push('README 缺少「前端 | 租户端 N 个页面 / M 条业务路由 … 个构件」一行，无法对账')
  }

  if (problems.length) {
    for (const item of problems) console.error(`[FAIL] ${item}`)
    process.exit(1)
  }
  console.log(`[OK] 数字一致：表 ${facts.tables} / 接口 ${facts.endpoints} / 页面 ${facts.views} / 路由 ${facts.routes} / 构件 ${facts.components}`)
  process.exit(0)
}

mkdirSync(dirname(target), { recursive: true })
writeFileSync(target, body, 'utf8')
console.log(`已写入 docs/project-facts.md：${JSON.stringify(facts)}`)
