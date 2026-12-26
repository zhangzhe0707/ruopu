# 架构

## 1. 定位

Ruopu 是面向私有化与多租户交付的企业 Agent 平台：

- **控制面**（FastAPI）：租户、权限、配额、审计、知识库、审批、编排与计费；
- **Agent 运行时**（Node）：进程内嵌入 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（下称 DSH），不自己再造 agent loop；
- **前端**：租户端 `web` 与平台运营台 `ops-web` 两套 Vue 3 应用，共用一个设计层 `design/`；
- **交付**：`SALES_MODE` 切换 `saas` / `private`，一条命令私有化部署，支持离线安装包、备份恢复与升级回滚。

## 2. 运行时拓扑

```text
        浏览器
          │
   ┌──────┴────────┐
   │               │
web (5173)   ops-web (5174)        租户端 / 平台运营台，共用 design/ 令牌与构件
   │               │
   └───────┬───────┘   axios，Bearer 或 X-API-Key
           ▼
  backend (8080, FastAPI)
    控制面：鉴权 → 租户上下文 → 仓储层强制租户过滤 → 服务 → 审计
           │
           │  X-Internal-Token（内部服务令牌，两进程共享）
           ▼
  agent-runtime (8090, Node ESM)
    每租户一个 DSH Context + LlmRuntime；会话落盘；回合状态回写后端
           │
           │  NDJSON  /api/internal/model/stream
           └──────────────► 回到 backend 的模型网关 ──► 上游 OpenAI 兼容端点
                                   │
                                   └──► PostgreSQL(+pgvector) / SQLite
```

生产形态（`deploy/docker-compose.yml`）在两者之前加 `edge` 做 TLS 终止与反向代理，数据层是
`postgres`（pgvector/pg16），迁移由一次性的 `migrate` 服务执行。

**一次对话的路径**：

1. 前端 `POST /api/chat/sessions/{id}/messages`；
2. 后端先把 `runtime_turns` 写成 `pending`（权威状态入库，不留在内存）；
3. 后端带内部令牌调运行时的 `/sessions/:id/turns`；
4. 运行时用**该租户自己的** DSH 实例跑一轮，模型调用经 NDJSON 回到网关——上游密钥只在网关，DSH 从不持有；
5. 回合结束写终态 `completed` / `failed` / `cancelled`；前端按 `seq` 增量拉取，支持断线重连去重；
6. 进程被强杀时，启动对账与定时扫描会把心跳过期的 `pending` 收敛为 `failed`，并补一条可读原因。

## 3. 组件

| 目录 | 职责 |
| --- | --- |
| `backend/app/api/` | 路由汇总 + 业务路由模块；所有接口返回统一错误结构 |
| `backend/app/core/` | 配置、连接池、迁移执行器、租户上下文、统一异常、时间约定 |
| `backend/app/models/` | ORM 定义；`__tablename__` 即表 |
| `backend/app/repositories/` | 仓储层：强制注入租户过滤 |
| `backend/app/services/` | 模型网关、检索、流程、协同、治理、沙箱、评测等服务 |
| `backend/migrations/` | PostgreSQL 与 SQLite 两套方言脚本；RLS 由 `scripts/pg_rls_setup.py` 应用 |
| `agent-runtime/src/` | 每租户 DSH 实例（`runtime-manager`）、路由、并发闸门与超时、心跳、会话存储 |
| `web/` | 租户端（Vue 3 + Vite） |
| `ops-web/` | 平台运营台：跨租户总览、停用恢复，以及 FDE「实施」域页面 |
| `design/` | 共享设计层：tokens、基础样式、40 个构件、字体、五道静态审计脚本 |
| `deploy/` | compose、Dockerfile、nginx、沙箱镜像、双机与代理 override |
| `scripts/` | 部署引擎、备份恢复、故障演练、离线打包、CI 与回归脚本 |
| `tools/fde/` | 实施交付 CLI（仅 Python 标准库） |
| `eval-sets/` | 120 问金标准评测集与跑分脚本 |
| `golden/` | 发版前「最小可信集」：黄金用例清单与执行器 |

## 4. 六个关键设计取舍

| 决策 | 理由 | 代价 |
| --- | --- | --- |
| 只有一个 Agent 内核（DSH） | 不在平台里再造一套 agent loop，工具调用、技能、会话都只有一份实现 | 能力边界受 DSH 版本约束（当前为 RC） |
| 模型凭据只在网关 | DSH 与运行时都不碰上游 key；换模型、换租户不动运行时 | 每次模型调用多一跳内网 |
| 回合权威状态入库 | 内存态在强杀后无从追溯，「悬挂回合」会永久卡住前端 | 每回合多两次写与一次对账扫描 |
| 租户上下文绑在 `Session.info` | FastAPI 同步依赖跑在线程池里，`ContextVar` 会跨线程失效 | 每个入口都必须显式 `attach`，否则失败闭 |
| 缺依赖时显式降级并说明原因 | 桩通道、关键词检索、`executed=false`、扫描件 422 都带具体原因，不伪装成功 | 每个降级点都要写清原因 |
| 评测按事实覆盖而非文本相似度 | 换一种说法仍然正确，整段相似度会误杀；漏掉关键数字必须扣分 | 措辞差异会少量误判，明细里留 `missing` / `partial` 可人工复核 |

## 5. 租户隔离

1. 请求进入时解析凭据（Bearer JWT 或 `X-API-Key`），把租户与用户绑到 `Session.info`；
2. 仓储层查询强制带租户过滤（`tenant_scope`），漏写会在测试与静态检查里暴露；
3. PostgreSQL 上可启用行级安全（RLS）：应用角色为普通角色，每次事务注入 `app.tenant_id`；
4. `scripts/check_tenant_filters.py` 作为提交门禁，阻止新增缺租户过滤的查询。

详见 [security.md](security.md)。

## 6. 能力域概览

| 能力域 | 关键实现 |
| --- | --- |
| 租户与身份 | 自助开通、成员与角色、部门与密级属性、OIDC 单点登录、TOTP、租户 API Key |
| 模型网关 | 三通道（租户自带 / 平台 / 桩）、配额与限流、流式转发、熔断与回退链 |
| 知识库与检索 | 多格式解析、OCR 插槽、分块与嵌入、关键词 + 向量双路融合、重排、拒答、引用定位 |
| 文档治理 | 版本与增量、去重、密级 ACL、批量导入、质量评分与生命周期 |
| 数据源接入 | 六类连接器、全量与增量同步、死信重放、字段级血缘 |
| 流程编排 | 图引擎（条件、人工任务、子流程、延时）、会签、超时升级、补偿、灰度发布 |
| 多智能体 | 计划拆解、分层并行、交接包、冲突裁决、人工接管 |
| 可观测 | 回合链路 span、检索与答案指标、差评复核、告警规则、日志导出 |
| 成本计量 | 价格目录版本化、分摊、账单导出、预算告警、只追加的计量更正 |
| 开放与扩展 | 工具/技能注册与高风险审批、容器沙箱、事件订阅、开发者配额 |
| 检索评测 | 金标准题库导入、端到端作答、事实覆盖打分、拒答准确率 |
| 平台运营台 | 跨租户总览与详情、停用/恢复、平台运营员鉴权 |
| FDE 实施 | 六阶段实施台账、实施令牌与证据包、六阶段可重入部署引擎、实施 CLI |

## 7. 部署形态

| | `private`（默认） | `saas` |
| --- | --- | --- |
| 运营台 | 不部署 | 部署 `ops-web` 与平台运营员 |
| 注册 | 关闭；安装时创建首个管理员 | 允许自助开通 |
| 入口 | 租户端 `:3000` / `:8443` | 租户端 + 运营台 `:3001` / `:8444` |
| `/api/docs` | 默认关闭 | 默认开启 |
| RLS | 建议开启（迁移后应用） | 建议开启 |

## 8. 边界（不在产品范围内）

- 不是 SaaS 托管服务，仓库不包含任何线上租户数据；
- 不内置 OCR 模型与向量库服务（依赖外部或 Docker 的 pgvector）；
- 不提供跨机器多副本集群编排（验证到单机多实例与数据节点分离）；
- DSH 当前是 RC 版本，版本固定在依赖锁文件中，升级需按 [development.md](development.md) 复跑评测。

## 9. 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | FastAPI / SQLAlchemy 2.0 / Pydantic 2 / psycopg 3（PyJWT、cryptography 用于 OIDC 验签） |
| Agent 运行时 | Node >= 24.9 / `@deepseek-ai/dsh` 0.2.2-rc.5 / `pg` |
| 前端 | Vue 3 / Vite / reka-ui / vue-router / pinia / vitest |
| 数据库 | SQLite（开发）与 PostgreSQL 16 + pgvector（生产） |
| 可选依赖 | Docker（容器沙箱）、tesseract + poppler（扫描件 OCR）、外部 OIDC（Dex / Keycloak） |
