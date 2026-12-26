# Ruopu 共享设计层

租户端 `web/` 与运营端 `ops-web/` 共用的唯一视觉来源：令牌、字体、自研构件、主题状态。

## 目录

| 路径 | 内容 |
| --- | --- |
| `styles/tokens.css` | 语义令牌。深色为 `:root` 默认，浅色在 `[data-theme="light"]` 完整覆盖 |
| `styles/fonts.css` | 4 个字族的 `@font-face`，文件在 `fonts/`，用相对路径引用 |
| `styles/base.css` | 重置、排版、`.surface` / `.surface-raised` / `.glass` 表面工具类 |
| `ui/` | 29 个自研构件（外观全自写，仅用 reka-ui 提供弹窗/下拉等行为与无障碍） |
| `lib/theme.ts` | 主题读写与切换，默认深色，持久化到 `localStorage['ruopu.theme']` |
| `scripts/audit-theme.mjs` | 双主题对比度、令牌外颜色字面量、投影与字体审计 |

## 使用方式

应用入口按顺序导入样式，并在挂载前初始化主题：

```ts
import '@design/styles/fonts.css'
import '@design/styles/tokens.css'
import '@design/styles/base.css'
import { initTheme } from '@design'

initTheme()
```

`vite.config.ts`、`vitest.config.ts` 与 `tsconfig.json` 都需要配置别名：

```ts
'@design': fileURLToPath(new URL('../design', import.meta.url))
```

```json
"paths": { "@/*": ["./src/*"], "@design/*": ["../design/*"], "@design": ["../design/index.ts"] }
```

## 约束

- 组件只引用令牌变量，不得写死颜色；`scripts/audit-theme.mjs` 会扫描 `ui/` 与应用源码。
- 不新增第二个品牌色：主强调只有青蓝一系，状态色（绿/琥珀/红）只用于状态语义。
- 投影只允许柔和层次（`--shadow-1/2/3`），不允许大面积发光与流动光效。
