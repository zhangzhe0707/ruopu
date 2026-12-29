# Ruopu 共享设计层

租户端 `web/` 与运营端 `ops-web/` 共用的唯一视觉来源：令牌、字体、自研构件、主题状态。

## 视觉依据

设计系统以 **OpenDesign 参考 `ibm`**（https://opendesign.cc/packs/ibm）为基准，按控制台场景做了适配：

- **色**：浅灰画布 `#F4F4F4`、白面板 `#FFFFFF`、炭黑墨色 `#161616`，唯一强调色 IBM Blue 60 `#0F62FE`（主行动与焦点同色）；状态色用 IBM Green 60 / Yellow 80 / Red 60。
- **字**：IBM Plex Sans 承担展示与正文（大标题 400 字重、负字距），IBM Plex Mono 管数据与编号，Noto Sans SC 作中文回退。
- **形**：圆角 4 / 8 / 12，1px 硬线优先，阴影只做极轻的浮起提示；动效 150 / 240 / 300ms，曲线 `cubic-bezier(0.2, 0, 0.38, 0.9)`。
- **主题**：`:root` 即浅色（默认），`[data-theme="dark"]` 是 IBM Gray 100 派生的深色完整覆盖。

## 目录

| 路径 | 内容 |
| --- | --- |
| `styles/tokens.css` | 语义令牌：浅色 `:root` 默认，深色在 `[data-theme="dark"]` 完整覆盖 |
| `styles/fonts.css` | 自托管字体声明（IBM Plex Sans / Mono、Noto Sans SC，Archivo 仅兼容保留） |
| `styles/base.css` | 重置、排版、`.surface` / `.surface-raised` / `.glass` 表面工具类 |
| `ui/` | 40 个自研构件（外观全自写，仅用 reka-ui 提供弹窗/下拉等行为与无障碍） |
| `lib/theme.ts` | 主题读写与切换，默认浅色，持久化到 `localStorage['ruopu.theme']` |
| `scripts/audit-theme.mjs` | 双主题对比度、令牌外颜色字面量、明度阶梯、投影与字体审计 |
| `scripts/audit-a11y.mjs` | 无障碍静态审计（可访问名、表头 scope、表格标签） |
| `scripts/audit-quality.mjs` | 界面质量审计（按下反馈、控件刻度、间距网格、列表四态） |
| `scripts/audit-motion.mjs` | 动效审计（时长与曲线必须来自令牌、减速兜底） |
| `scripts/audit-portal-css.mjs` | 弹层作用域审计（Teleport 出去的浮层不能依赖 scoped 样式） |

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
- 不新增第二个品牌色：主强调只有 IBM 蓝一系，状态色（绿 / 黄 / 红）只用于状态语义。
- 投影只允许 `--shadow-1/2/3/pop` 四档极轻层次，不允许大面积发光与流动光效。
- 时长与曲线只能来自 `--dur-*` / `--ease-*`，由 `audit-motion.mjs` 把关。
