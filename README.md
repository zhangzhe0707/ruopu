# Ruopu

[![CI](https://github.com/zhangzhe0707/ruopu/actions/workflows/ci.yml/badge.svg)](https://github.com/zhangzhe0707/ruopu/actions/workflows/ci.yml)
[![开源核心 License](https://img.shields.io/badge/core-Apache--2.0-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/zhangzhe0707/ruopu?display_name=tag&sort=semver)](https://github.com/zhangzhe0707/ruopu/releases)

**GitHub（主站 · Issue / PR）**：<https://github.com/zhangzhe0707/ruopu> ｜ **Gitee（镜像）**：<https://gitee.com/zhagnzhe0707/Ruopu-ai> ｜ **官网**：<https://zhangzhe0707.github.io/ruopu/>

面向私有化与多租户交付的企业 Agent 平台：FastAPI 控制面负责租户、权限、配额、审计、知识库、审批与计费，Agent 循环交给进程内嵌入的 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（下称 DSH），一条命令即可私有化部署。

**License**：开源核心 Apache-2.0，商业版另行授权（[COMMERCIAL.md](COMMERCIAL.md)） ｜ **版本**：v0.2.0 ｜ **文档**：[docs/README.md](docs/README.md)

## 为什么 / 适合谁

企业内部落地 Agent 常见的三件事：数据不能出内网、权限和审计要经得起检查、部署交付要能被运维接住。Ruopu 把这三件事放进同一套代码：

- **真多租户**：租户上下文、仓储层强制过滤、PostgreSQL RLS、静态扫描棘轮，另有跨租户运营台；
- **可审计的治理面**：高风险工具人工审批、成员/模型配额、成本折算、全链路审计与导出；
- **完整交付形态**：`SALES_MODE` 切换 `saas` / `private`，一键部署、离线安装、备份恢复、故障演练、升级回滚。

适合：

- 要在内网落地 Agent 平台的企业平台团队；
- 给客户做私有化交付的集成商 / 实施团队（附 FDE 实施工作台，见 [docs/fde.md](docs/fde.md)）；
- 研究多租户隔离、审批审计、RAG 与 Agent 运行时如何拼在一起的后端工程师。

> 不是 SaaS 托管服务；不是低代码工作流工具；不内置 OCR 模型与向量库服务；DSH 当前为 RC 版本。

## 它能做什么

| 能力域 | 关键实现 |
| --- | --- |
| 租户与身份 | 自助开通、成员与角色、部门与密级属性、OIDC 单点登录、TOTP、租户级 API Key |
| 模型网关 | 三通道（租户自带 / 平台 / 桩）、配额与限流、流式转发、熔断与回退链 |
| 知识库与检索 | 多格式解析、OCR 插槽、分块与嵌入、关键词 + 向量融合、重排、拒答、引用定位 |
| 文档治理 | 版本与增量、去重、密级 ACL、批量导入、质量评分与生命周期 |
| 数据源接入 | 六类连接器、全量与增量同步、死信重放、字段级血缘 |
| 流程编排 | 图引擎（条件、人工任务、子流程、延时）、会签、超时升级、补偿、灰度发布 |
| 多智能体 | 计划拆解、分层并行、交接包、冲突裁决、人工接管 |
| 可观测与成本 | 回合链路 span、检索/答案指标、差评复核、告警、价格目录、分摊、账单与预算 |
| 开放与扩展 | 工具/技能注册与高风险审批、容器沙箱、事件订阅、开发者配额 |
| 检索评测 | 金标准题库导入、端到端作答、事实覆盖打分、拒答准确率 |
| 平台运营台 | 跨租户总览与详情、停用/恢复（立即全面拦截） |
| FDE 实施与交付 | 六阶段实施台账、实施令牌与证据包、六阶段可重入部署引擎、实施 CLI |

## 架构

```text
        浏览器
          │
   web (5173)  ops-web (5174)      租户端 / 平台运营台，共用 design/ 令牌与构件
          │
          ▼
   backend (8080, FastAPI)
     控制面：鉴权 → 租户上下文 → 仓储层强制租户过滤 → 服务 → 审计
          │  X-Internal-Token
          ▼
   agent-runtime (8090, Node ESM + DSH)      每租户一个 DSH 实例，会话落盘
          │  NDJSON /api/internal/model/stream
          └──────► backend 模型网关 ──────► 上游 OpenAI 兼容端点
                              │
                              └─────► PostgreSQL(+pgvector) / SQLite
```

生产形态（`deploy/docker-compose.yml`）在入口前加 `edge`（TLS 终止），数据层为 `postgres`（pgvector/pg16），迁移由一次性的 `migrate` 服务完成。设计取舍见 [docs/architecture.md](docs/architecture.md)。

## 快速开始

### 前置

| 依赖 | 版本要求 | 必需性 |
| --- | --- | --- |
| Python | 3.12+ | 必需 |
| Node.js | >= 24.9（DSH 要求） | 必需 |
| Docker + Compose v2 | 近期版本 | 生产部署 / 沙箱需要 |
| PostgreSQL + pgvector | 16 + 0.8+ | 可选，生产库形态；开发用 SQLite |
| Bash | Git Bash / WSL / Linux | 跑 `scripts/*.sh` |

### 方式 A：单实例生产（一条命令）

```bash
bash scripts/deploy_up.sh                              # 默认 private（单客户私有化）
SERVER_NAME=agent.corp.local bash scripts/deploy_up.sh  # 指定域名
bash scripts/deploy_up.sh --saas                        # 多租户 SaaS（含运营台）
bash scripts/deploy_up.sh --allow-stub                  # 暂无模型，先装起来（对话走桩）
```

部署引擎按六阶段执行：**预检 → 制品就绪 → 数据层 → 应用层 → 入口层 → 验证**。每段有前置条件、
产物与幂等指纹，写 journal，支持 `--plan`、`--resume`、`--from`、`--rollback`、`--upgrade`，
改动性阶段前自动快照。任何一步失败都以非零退出码结束，不留「半起」状态。

入口：租户端 `http://<host>:3000`（HTTPS `:8443`）；运营台（仅 saas）`:3001` / `:8444`。

### 方式 B：本地开发

```bash
cp .env.example .env        # 留空即以桩通道启动
bash scripts/dev_up.sh      # 建 venv、装依赖、起 backend + runtime + web + ops-web
```

停止：`bash scripts/dev_down.sh`；日志在 `tmp/logs/`。

### 方式 C：内网离线安装

```bash
# 联网机器：导出镜像 + 代码 + 安装脚本（产物 dist/ruopu-offline-<commit>/）
bash scripts/offline_bundle.sh

# 内网机器：拷入后一条命令（校验 → docker load → 同一条部署流程）
bash install.sh
```

私有化 / 离线安装的完整步骤、目标机要求与内网模型接法见 [docs/deployment.md](docs/deployment.md)。

### 接真实模型

在 `.env`（或 `.env.deploy`）里填三项即可，不需要改代码：

```ini
LLM_BASE_URL=https://api.example.com/v1     # OpenAI 兼容，含 /v1
LLM_API_KEY=sk-...
LLM_MODEL=your-model-name
LLM_EMBEDDING_MODEL=your-embedding-model    # 可选；填了才走真实向量，否则回落关键词
LLM_INPUT_PRICE_PER_1K=0.002                # 可选参考价（元/1K），用于费用折算
LLM_OUTPUT_PRICE_PER_1K=0.008
```

重启后端后 `POST /api/diagnostics/model/probe` 返回 `mode=live`；对话 `channel` 从 `stub` 变成 `dsh`。
三项不配齐时以桩通道启动，可用于离线演示，但**不能作为交付证据**。
费用折算只使用你显式配置的单价，不会猜测供应商价格；不填时页面标为「未定价」，
租户在「用量与费用」里登记的单价优先。

Windows 开发机上如果凭据放在用户环境变量里，也可以不写进 `.env`：把 `LLM_BASE_URL` /
`LLM_API_KEY` 留空，后端会回退到 `HAIMACLOUD_API_HOST` / `HAIMACLOUD_API_Key`
（Windows 环境变量名大小写不敏感，`HAIMACLOUD_API_KEY` 同样识别；值写到 `/v1` 这一级，
只写主机时会自动补 `https://` 与 `/v1`）。嵌入未单独配置时同样沿用这两个变量。
显式的 `LLM_BASE_URL` / `LLM_API_KEY` 优先级更高，`.env` 里填了就不会被环境变量覆盖。

### 首次跑通检查

| 检查 | 命令 | 期望 |
| --- | --- | --- |
| 后端存活 | `curl http://127.0.0.1:8080/api/health` | `status=ok`、`database.ok=true` |
| 模型通道 | 同上，看 `llm_configured` | 未配为 `false`（桩） |
| 注册/登录 | `POST /api/auth/register` 或登录页 | 返回 `access_token` |
| 知识入库 | `POST /api/knowledge/text` | `chunk_count>=1` |
| 检索 | `POST /api/knowledge/search` | `hits>=1`，带引用 |
| 端到端 | `python scripts/e2e.py` | 全部通过 |

## 部署形态：private vs saas

| | `private`（默认） | `saas` |
| --- | --- | --- |
| 运营台 | 不部署 | 部署 `ops-web` 与平台运营员 |
| 注册 | 关闭；安装时创建首个管理员 | 允许自助开通 |
| 入口 | 租户端 3000 / 8443 | 租户端 + 运营台 3001 / 8444 |
| `/api/docs` | 默认关闭 | 默认开启 |
| 账号引导 | 安装时自动完成首个管理员初始化 | 运营员 + 自助开通 |

两种形态由 `SALES_MODE` 切换，组件集合不同而不是一个开关级的小差别。
详见 [docs/deployment.md](docs/deployment.md) 与 [docs/security.md](docs/security.md)。

## 配置

完整样板见 [.env.example](.env.example)，逐项说明见 [docs/configuration.md](docs/configuration.md)。
几个最常用的：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SALES_MODE` | `saas` | `private` / `saas` |
| `DATABASE_URL` | 空（SQLite） | 生产用 PostgreSQL + pgvector |
| `RLS_ENABLED` | `0` | PostgreSQL 行级安全开关 |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 空 | 上游模型（不配即桩通道） |
| `JWT_SECRET` | 自动生成 | 令牌签名密钥 |
| `API_DOCS_ENABLED` | 按形态 | `private` 默认关闭 |
| `LOGIN_MAX_FAILURES` | `5` | 登录防爆破阈值 |

## 目录结构

```text
ruopu/
├── backend/           FastAPI 控制面（api / core / models / repositories / services / migrations）
├── agent-runtime/     Node ESM，进程内嵌入 DSH
├── web/               租户端（Vue 3 + Vite）
├── ops-web/           平台运营台（含 FDE 实施域页面）
├── design/            共享设计层：tokens、40 个构件、字体、五道设计审计脚本
├── deploy/            compose、Dockerfile、nginx、沙箱、双机/代理 override
├── scripts/           部署引擎、备份恢复、故障演练、离线打包、CI、黄金用例执行器
├── tools/             mock_llm 与 fde 实施 CLI
├── golden/            发版前最小可信集（黄金用例）
├── eval-sets/         120 问金标准评测集与跑分脚本
├── site/              项目官网（GitHub Pages 静态站点，无外部依赖）
└── docs/              文档（索引见 docs/README.md）
```

## 工程规模与事实

以下数字由 `node scripts/gen_facts.mjs` 从源码扫描生成，不手写（详见 [docs/project-facts.md](docs/project-facts.md)）：

| 维度 | 实测值 |
| --- | --- |
| 后端 | 模型与路由、服务分层；接口与数据表数量见 `project-facts.md` |
| 前端 | 租户端 26 个页面 / 26 条业务路由；共享设计层 40 个构件；59 个测试文件 / 194 项用例；运营台 7 个页面 |
| 数据表 / 接口 | 141 张表 / 297 个接口 |
| 运行时 | 4 个套件 / 22 个用例（Node `--test`） |

## 测试与 CI

```bash
bash scripts/ci.sh                 # 全部静态与单测门禁（日志写 tmp/ci/）
python scripts/golden_suite.py     # 黄金用例集（core 层）；--tier all 跑三层
bash scripts/selftest.sh           # 本地一键自测（起本地替身 → 后端 → 运行时 → 前端 → 冒烟）
```

CI 门禁包含：租户过滤静态检查、后端全量、运行时、前端类型检查/单测/构建、运营台单测与构建、
FDE 工具单测、五道设计审计（主题/无障碍/界面质量/动效/弹层作用域）、数字漂移门禁、国际化棘轮、
内嵌 widget 构建。GitHub Actions 另有两个独立作业：`pg-rls`（pgvector/pg16 + 最小权限角色，
跑 PostgreSQL + RLS 模式的后端全量，SQLite 下被跳过的 10 条用例在这里执行）与 `e2e-ui`
（4 条 Playwright 关键交互）。需要外部依赖的测试（Docker、OCR、真实模型、OIDC）按需用 `scripts/` 下的专项脚本运行。
详见 [docs/development.md](docs/development.md)。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/README.md](docs/README.md) | 文档总索引与阅读路径 |
| [docs/architecture.md](docs/architecture.md) | 架构、组件、关键设计取舍 |
| [docs/design-system.md](docs/design-system.md) | 设计系统（OpenDesign · IBM 参考）与令牌口径 |
| [docs/deployment.md](docs/deployment.md) | 私有化与离线安装 |
| [docs/configuration.md](docs/configuration.md) | 环境变量清单 |
| [docs/security.md](docs/security.md) | 租户隔离、认证、密钥、RLS |
| [docs/operations.md](docs/operations.md) | 运维、备份恢复、故障处置、升级回滚 |
| [docs/development.md](docs/development.md) | 开发、测试、CI、黄金用例 |
| [docs/api.md](docs/api.md) | 接口约定与分组 |
| [docs/fde.md](docs/fde.md) | FDE 实施部署手册（六阶段台账、CLI 十命令、部署引擎） |
| [docs/user-guide/README.md](docs/user-guide/README.md) | 面向用户的使用手册（12 篇） |
| [docs/project-facts.md](docs/project-facts.md) | 工程事实（脚本生成） |
| [golden/README.md](golden/README.md) | 黄金用例集说明 |

## 实施与交付（FDE）

FDE 实施部署平台与 Ruopu 同仓发布，是可选模块：后端 `/api/fde/*`（8 张表）、
ops-web「实施」域、六阶段可重入部署引擎 `scripts/deploy_engine.sh`（`deploy_up.sh` 为兼容薄壳）、
实施 CLI `tools/fde/fde.py`（仅标准库，十命令：`init plan preflight render deploy upgrade accept eval guardrails report`）。
详见 [docs/fde.md](docs/fde.md)。

## 开源核心与商业版

Ruopu 采用「开源核心 + 商业版」双许可：

- **开源核心（Apache-2.0）**：本仓库全部公开代码与文档，包括 FDE 实施平台、六阶段部署引擎、离线安装、备份恢复与公开文档。可免费自托管、二次开发和商业使用；
- **商业版（单独授权）**：商业版企业模块、长期支持（LTS）、SLA、合规交付与定制开发，具体范围以商业合同为准，见 [COMMERCIAL.md](COMMERCIAL.md)；
- **贡献**：外部贡献需同意 [CLA.md](CLA.md)，以便项目按开源与商业两条轨道分发；未确认 CLA 的 PR 暂不合并。

已以 Apache-2.0 发布的能力不会撤回；商业版只做增量扩展与企业服务。

## 贡献与安全

- **Issue / PR 主站**：[GitHub](https://github.com/zhangzhe0707/ruopu)；[Gitee](https://gitee.com/zhagnzhe0707/Ruopu-ai) 仅为代码镜像，不处理 issue / PR；
- 参与贡献见 [CONTRIBUTING.md](CONTRIBUTING.md)（需同意 [CLA.md](CLA.md)）；
- 报告漏洞见 [SECURITY.md](SECURITY.md)（使用 GitHub 私密漏洞报告，不要开公开 issue）；
- 社区准则见 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)；
- 版本记录见 [CHANGELOG.md](CHANGELOG.md)，路线图见 [ROADMAP.md](ROADMAP.md)。

## 已知限制

- DSH 固定 `0.2.2-rc.5`（RC），升级前需复跑评测与黄金用例；
- 单实例验证到同机多实例与数据节点分离；跨机器多副本集群编排不在范围内；
- 国产化 OS（麒麟 / 统信 / openEuler）仅做静态识别与安装指引，未实机验证；
- 扫描件 OCR 需要外部 tesseract，未内置；
- 钉钉/企业微信等国产 IM 连接器不在首版范围内（数据源连接器见 API）。

## License / 致谢

- 开源核心以 [Apache License 2.0](LICENSE) 发布；商业版模块与企业服务按 [COMMERCIAL.md](COMMERCIAL.md) 单独授权；
- 第三方组件与许可见 [NOTICE](NOTICE)；
- 外部贡献的版权与再许可安排见 [CLA.md](CLA.md)；
- 感谢 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 提供 Agent 运行时内核；
- 字体 Noto Sans SC 以 SIL OFL 1.1 许可分发，见 `design/fonts/`。
