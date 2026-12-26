#!/usr/bin/env node
/**
 * 弹层样式作用域审计。
 *
 * 背景：reka 的 *Portal 组件（SelectPortal / PopoverPortal / DropdownMenuPortal …）
 * 把内容 Teleport 到 body。传出去的那个节点是组件的根节点，而 Vue 只会把
 * 作用域属性写给「根节点是普通元素」的组件；Portal 这层根是 Presence/Teleport，
 * 属性传不下去。实测这些节点上没有 data-v-xxx，写在 <style scoped> 里的规则
 * 一条都不命中——弹层会变成无背景、无边框、position: static 的裸列表，
 * 直接压在页面内容上。
 *
 * 这类问题肉眼只在「打开弹层」时才看得见，构建、类型检查、单测全绿也发现不了，
 * 所以用静态审计兜住：portal 内作为组件根的元素上的 class，不允许出现在 scoped 块里。
 */
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'

const UI_DIR = process.argv[2] || 'design/ui'
const violations = []
let scanned = 0

/**
 * 例外：reka 的 Dialog 链路能把作用域属性穿透到弹层节点。
 *
 * 2026-12-01 实测：打开「新建数据源」对话框后，.ldialog__overlay / .ldialog /
 * .ldialog__title / .ldialog__close 都带 data-v-e04f7751，样式正常生效，
 * 所以 LDialog / LDrawer 保留 scoped 写法。
 *
 * 注意：本脚本只看源码，看不见运行时属性。升级 reka-ui 后必须重新打开一次
 * 对话框核对 data-v 是否还在，否则对话框会静默退化成无样式。
 */
const SCOPE_SAFE_PORTALS = new Set(['DialogPortal'])

const files = readdirSync(UI_DIR).filter((f) => f.endsWith('.vue'))

for (const file of files) {
  const full = join(UI_DIR, file)
  // 先去掉注释：说明文字里会引用 `<style scoped>` 这种写法，不去掉会把全局块误判成 scoped 块
  const src = readFileSync(full, 'utf8').replace(/<!--[\s\S]*?-->/g, '')
  const template = src.match(/<template>([\s\S]*)<\/template>/)
  if (!template) continue
  scanned += 1

  // scoped 块里出现的类名集合
  const scopedClasses = new Set()
  for (const block of src.matchAll(/<style\s+scoped>([\s\S]*?)<\/style>/g)) {
    for (const m of block[1].matchAll(/\.([a-zA-Z][\w-]*)/g)) scopedClasses.add(m[1])
  }
  if (!scopedClasses.size) continue

  // portal 片段里，作为组件根的元素所带的 class
  const portalClasses = new Map()
  for (const portal of template[1].matchAll(/<(\w+Portal)\b[^>]*>([\s\S]*?)<\/\1>/g)) {
    if (SCOPE_SAFE_PORTALS.has(portal[1])) continue
    for (const tag of portal[2].matchAll(/<([A-Z]\w+)\b([^>]*)>/g)) {
      const attrs = tag[2]
      const classAttr = attrs.match(/\bclass="([^"]+)"/)
      if (!classAttr) continue
      for (const cls of classAttr[1].split(/\s+/).filter(Boolean)) {
        portalClasses.set(cls, tag[1])
      }
    }
  }

  for (const [cls, tag] of portalClasses) {
    if (scopedClasses.has(cls)) {
      violations.push({
        file: relative(process.cwd(), full),
        cls,
        tag,
        message: `<${tag} class="${cls}"> 是 Teleport 出去的组件根，scoped 属性落不到它上面`,
      })
    }
  }
}

console.log(`弹层作用域审计：扫描 ${scanned} 个构件，发现 ${violations.length} 处问题`)
for (const v of violations) {
  console.log(`  ${v.file}  .${v.cls}  ${v.message}`)
  console.log(`     → 把 .${v.cls} 的规则移到非 scoped 的 <style> 块（类名已带前缀，不会外溢）`)
}

if (violations.length) {
  console.log('\n结论：不通过')
  process.exit(1)
}
console.log('结论：通过（所有弹层根节点样式都不在 scoped 块内）')
