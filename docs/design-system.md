# 设计系统：IBM 企业级克制

> 视觉依据：OpenDesign 参考 `ibm`（https://opendesign.cc/packs/ibm，经 OpenDesign MCP 的
> `get_design_system` / `fetch_design_spec_markdown` 取回真实 tokens 与 11 层规范）。
> 这是**适配**，不是照搬：IBM.com 是营销站，这里把同一套设计语言落到数据密集的控制台。
> OpenDesign 对该参考的评审状态是 `specification: not-validated`、`source: not-validated`、
> `license: unknown`、`human_review: pending`；本项目只把它当作视觉 token 参考，
> 不引入其素材或代码，因此不构成素材授权依赖。

## 1. 色彩

浅色（默认，`:root`）：

| 角色 | 令牌 | 值 |
| --- | --- | --- |
| 画布 / 卡片 / 次级底 / 最深 | `--c-bg` / `--c-surface` / `--c-surface-2` / `--c-surface-3` | `#F4F4F4` / `#FFFFFF` / `#F8F8F8` / `#E0E0E0` |
| 墨色 / 次级 / 弱文字 | `--c-text` / `--c-text-dim` / `--c-text-mute` | `#161616` / `#525252` / `#6F6F6F` |
| 描边 / 强描边 | `--c-line` / `--c-line-strong` | `#E0E0E0` / `#8D8D8D` |
| 唯一强调色（焦点、链接、数据） | `--c-accent` | `#0F62FE`（IBM Blue 60） |
| 主行动（实心按钮） | `--c-action` | `#0F62FE`（与强调同色） |
| 状态：完成 / 待定 / 故障 | `--c-ok` / `--c-warn` / `--c-fault` | `#198038` / `#8D6708` / `#DA1E28` |
| 待处理 | `--c-attention` | `#8D6708` |

深色（`[data-theme="dark"]`）由 IBM Gray 100 派生：`#161616` 画布、`#262626` 卡片、
`#333333` 次级底、`#F4F4F4` 正文、`#78A9FF` 强调、`#42BE65` / `#F1C21B` / `#FF8389` 状态。

双主题下正文、次级文字、弱文字、强调色与状态色在画布 / 卡片 / 次级底上均 ≥ 4.5:1，
由 `design/scripts/audit-theme.mjs` 逐项校验。

## 2. 字体

- 展示与正文：**IBM Plex Sans**（400 / 500），中文回退 Noto Sans SC；大标题 400 字重、负字距。
- 数据与编号：**IBM Plex Mono**（400 / 500），`tabular-nums`。
- 不打包 700 字重，避免浏览器合成假粗体；标题默认 500。
- 字号沿用控制台刻度：11 / 12 / 13 / 14 / 16 / 18 / 20 / 28 / 30px（页标题 30px）。

## 3. 形与密度

| 项 | 值 |
| --- | --- |
| 圆角 | 4px（控件）/ 8px（卡片）/ 12px（浮层）/ 80px（胶囊） |
| 间距 | 4px 基数：2 / 4 / 8 / 12 / 16 / 20 / 24 / 32 / 48 / 64 |
| 控件高度 | 36px（默认）/ 30px（小）/ 44px（大） |
| 表格行高 | 46px，表头 36px |
| 内容宽 | 1280px（12 栏网格，gutter 24px） |
| 边框 | 1px 硬线优先；卡片扁平不浮，阴影只做极轻提示 |

## 4. 动效

- 时长：`--dur-1` 150ms、`--dur-2` 240ms、`--dur-3` 300ms、`--dur-4` 360ms、退场 150ms。
- 曲线：`cubic-bezier(0.2, 0, 0.38, 0.9)`（IBM 规范）；循环动效单独一档。
- 全局 `prefers-reduced-motion` 兜底；组件不得写死时长与曲线（`audit-motion.mjs` 把关）。

## 5. 组件映射（摘）

| 构件 | IBM 化处理 |
| --- | --- |
| `LButton` | 实心 = IBM 蓝底白字；描边 = 蓝边蓝字（hover 蓝洗底）；4px 圆角，无投影 |
| `LInput` / `LSelect` / `LTextarea` | 1px 强描边；聚焦为 1px 边框 + 1px 内描边（IBM 2px 焦点），不再用外发光 |
| `LTable` | 表头 `#F8F8F8`、1px 分隔线；当前行 2px 蓝色左线；窄屏折叠为卡片 |
| `LTag` / `.badge` | 4px 圆角矩形 + 1px 描边 + 色点（Carbon Tag 语法），不再用胶囊 |
| `LStat` | 大数字 30px / 400 字重 / 负字距，卡片扁平 |
| `LStamp` / `LPlateName` | 去掉旋转与切角，方形边框 |
| 外壳（App.vue） | 56px 顶条 + 44px 导航；激活项 2px 蓝色下划线（IBM 标签页式）；2×2 网格品牌标 |

## 6. 机器约束

`scripts/ci.sh` 里的五道设计审计：主题（对比度 / 字面量 / 明度阶梯 / 字体 / 投影）、
无障碍、界面质量、动效、弹层作用域。任何颜色、时长、曲线只能来自 `design/styles/tokens.css`。
