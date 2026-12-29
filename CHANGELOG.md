# 更新记录

本文件格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

针对 2026-12-26 项目分析与测试报告的 P1 项收口。

### 修复

- 浏览器交互用例 `web/e2e/tasks.spec.ts`：造的是已完成任务却在「进行中」筛选下断言；改为验证「全部可见 → 进行中排除并显示空态 → 已完成可见 → 点击进详情」；
- `scripts/e2e_ui.sh`：后台子 shell 的 PID 杀不掉 Windows 孙进程，残留进程占着数据库与端口、下一次跑会复用旧服务；改为 `exec` 启动、退出等端口释放、开跑前检测端口占用；
- `fde_run_events.occurred_at_ms` 由 `INTEGER` 改为 `BIGINT`（毫秒时间戳超过 32 位；SQLite 不校验整数宽度，PostgreSQL 报 `NumericValueOutOfRange`），新增迁移 `backend/migrations/postgresql/011_fde_event_ms_bigint.sql`；
- `tests/test_sandbox.py::test_purge_removes_expired_runs`：在行级安全下无租户会话插入 `sandbox_runs` 被策略拒绝，改用 `tenant_session` 绑定租户。

### 新增

- `scripts/e2e.py` 每步补齐业务断言：检索第一名、引用非空、消息条数与增量回放、审批先挂起后执行、工作流终态与节点、定时任务、配额 429、审计 CSV；
- RLS 专项新增 2 条用例：子表（`chat_messages` / `chunks`）不带 WHERE 的裸查询只看到本租户；跨租户访问会话与文档子资源一律 404；
- CI：`scripts/ci.sh` 增加运营台单测（15 项）与 FDE 工具单测（21 项）两关；配置 `RUOPU_TEST_DATABASE_URL` 时追加 PostgreSQL + RLS 全量；GitHub Actions 新增 `pg-rls`（pgvector/pg16 + 最小权限角色）与 `e2e-ui`（Playwright）两个作业；Playwright 支持 `E2E_CHANNEL=` 切换到自带 Chromium；
- `docs/security.md` 记录 40 处租户过滤基线的逐项复核结论。
- 模型凭据支持 Windows 用户环境变量别名 `HAIMACLOUD_API_HOST` / `HAIMACLOUD_API_Key`（兜底 `LLM_BASE_URL` / `LLM_API_KEY`，显式 `LLM_*` 优先；主机只写域名时自动补 `https://` 与 `/v1`；离线测试夹具同步清除，避免误打真实上游）。

### 验证

- SQLite：397 passed / 10 skipped（10 条为 PostgreSQL 专属用例；含 10 条模型凭据别名用例）；
- PostgreSQL + RLS（最小权限角色）：397 passed；
- Playwright 交互 4/4；`scripts/e2e.py` 13/13（桩模型通道）；
- Windows 用户环境变量真实模型联调 8/8：探活 `mode=live`（`deepseek-v4-1-flash`）、真实嵌入 `semantic`、检索 `hybrid`、DSH 对话 `channel=dsh` 带引用、用量计量。

### 2026-12-27 全量测试报告修复

- 拒答判定改为联合词面覆盖与语义证据：强语义放行；词面不足但语义落在边界带时不再前置拒答，
  而是交生成阶段按引用原文核验；聊天的资料提示词同步明确「资料不足就说不知道」。
  真实 120 题评测由 97% 恢复到答案正确率 100%、误拒答 0、库外拒答 100%；
- 422 校验错误只返回 `type` / `loc` / `msg`，不再回显 `input` / `ctx`；未声明的 `secret`
  不会再出现在响应与访问日志中；
- 增加可选的平台参考单价 `LLM_INPUT_PRICE_PER_1K` / `LLM_OUTPUT_PRICE_PER_1K`
  （每 1K tokens，须两项都填）；租户单价优先、平台参考价兜底；用量页明确标「未定价」，
  「录入单价」直接预填未定价模型，不再默认填 `ruopu-stub`；
- `scripts/e2e_extended.py` 对齐当前契约：验证 BYOK 加密保存且不回显、非法 `secret` 拒绝且不回显，
  直连诊断按平台模型是否配置动态断言；
- 工具 schema 入参改用 Pydantic 别名，消除两处字段遮蔽警告；OIDC 本地 Dex 配置统一为
  `client_id=ruopu` / `ruopu-dev-secret`。

### 验证（2026-12-27）

- SQLite：403 passed / 10 skipped（仅 1 条 Starlette 第三方弃用警告）；
- PostgreSQL 16 + pgvector + RLS（最小权限角色）：413 passed / 0 failed；
- 真实模型 120 题：Recall@5 100%、参考文档排第一 100%、答案正确率 100%、严格通过率 100%、
  拒答准确率 100%、有答案却拒答 0、平均时延约 1.19 秒；
- 真实模型探活后费用折算：57 tokens → 0.0002 CNY（平台参考价口径，`price_source=platform_default`）；
- `scripts/e2e_extended.py` 33/33；OIDC 真实 Dex（含密钥轮换）16/16；
- 租户过滤静态扫描：40 个基线内、新增 0。

### 2026-12-28 复测报告收口

- 任务级费用：`usage_records` 新增 `chat_session_id`，平台任务号从对话经 DSH 运行时、
  模型网关一直传到计量流水；会话列表、详情与回合响应都返回 `usage`
  （tokens、请求数、折算费用、是否已定价）。聊天页头部、本次任务详情栏与任务列表
  都展示真实费用，未定价模型显示「未定价」，不再用 0 元或「—」冒充。
- 移动端表格：`LTable` 在 ≤760px 自动把每行折叠成「列名 + 值」卡片，操作按钮不再被
  横向裁掉；知识库文档名、任务副标题、团队设置操作在 390px 下可完整阅读。
- 移动端顶栏：租户端「等你确认」在窄屏收成「确认 + 计数」，不再折行；运营台隐藏
  副标题与账号，只保留页面名、主题与退出。
- 开发环境字体：`web` / `ops-web` 的 Vite `server.fs.allow` 放开仓库根，
  共享 `design/fonts` 经 `/@fs/` 访问不再 403；生产构建不变。
- 新增迁移 `backend/migrations/sqlite/008_usage_chat_session.sql`、
  `backend/migrations/postgresql/012_usage_chat_session.sql`（任务号索引）。

### 验证（2026-12-28）

- SQLite：404 passed / 10 skipped；PostgreSQL 16 + pgvector + RLS：414 passed / 0 failed；
- 前端：59 个测试文件 / 194 项用例；`vue-tsc`、`vite build`、运营台类型检查与构建通过；
- Agent Runtime：22/22；Playwright 交互 4/4；
- 390px 实拍：知识库、任务、聊天、团队设置、运营台租户页均无页面级横向溢出、
  无按钮越界、无 4xx 请求；聊天页显示真实费用（如 `¥0.0008`）；
- 开发环境 `web` / `ops-web` 的共享字体请求均返回 200。

### 2026-12-28 故障复测收口：数据库冻结时业务请求快速失败

- `backend/app/core/db.py`：`get_db()` 在取会话前过**可用性闸门**（仅 PostgreSQL）。
  数据库被冻结（容器 `pause`、进程卡死）时，`statement_timeout` 不会计时、
  `tcp_user_timeout` 在对方内核照常 ACK 时也不触发，业务请求原本会一直挂到客户端
  90 秒超时；客户端放弃后服务端线程仍卡在查询上，库恢复后那条请求接着跑完整回合、
  仍占着会话的 in-flight 锁，紧接着的重试就得到 `409 该会话已有回合在执行`。
  闸门把这段等待压到 0–2 秒并返回 `503 database_unavailable`（带 `Retry-After: 3`），
  请求不写用户消息、不占会话锁，恢复后同一会话立刻可用。SQLite 不做闸门（本地锁
  由 `busy_timeout` 处理）。
- `db.ping()` 改为**单飞探针**（同一时刻只有一条探活连接）：冻结期间反复探活不再
  每次新开连接/线程把连接池占满；`is_available()` 结果缓存 1 秒，正常路径最多每秒
  一次 `SELECT 1`。健康检查仍返回自己的 degraded 载荷，不经过业务闸门。
- `scripts/fault_drill.py` 的数据库演练改为断言业务请求在 20 秒内返回 503（原来
  客户端 90 秒超时也算「失败返回」，掩盖了挂死）。
- 新增 `backend/tests/test_db_availability.py`（3 条）与黄金用例 `G-DB-01`。

### 验证（2026-12-28 故障复测）

- 真实暂停 PostgreSQL 容器：健康检查 503 / 3.0 秒；业务请求 503 / 0.0–2.0 秒
  （带 `Retry-After: 3`）；恢复后同一会话 200（不再 409）——探针 13/13；
- SQLite：407 passed / 10 skipped；PostgreSQL 16 + pgvector + RLS：417 passed / 0 failed；
- 黄金用例集 61 条（core 50 / live 8 / model 3，19 条 P0），core 50/50 通过。

### 2026-12-28 故障复测二次收口：成功缓存窗口、恢复延迟与请求截止时间

- 复测 P1：健康检查成功后 0.265 秒暂停数据库、再直接发消息——旧实现复用 1 秒内的
  成功探活结果穿过闸门，重新走回「挂到客户端 90 秒超时 → 恢复后旧请求跑完并占着
  会话 in-flight 锁 → 重试 409」的老路。
- `is_available()` 只缓存「可用」：读请求（GET/HEAD/OPTIONS）复用 1 秒内的成功结果；
  写请求（POST/PUT/PATCH/DELETE）一律实时探活（`fresh=True`），不使用成功缓存。
- 失败结果不再缓存：数据库恢复后第一个请求直接重新探活并成功（旧实现在恢复后不刷新
  健康检查时，首个请求会先吃一个 503，等 1 秒缓存过期才通）。
- `db.ping()` 探针「快速失败」（连接被拒绝/被断开，例如数据库刚重启）时在剩余预算内
  再试一轮；挂住的探针（数据库被冻结）不重试。
- `backend/app/services/chat.py`：进入模型调用前检查请求截止时间
  （`CHAT_TURN_DEADLINE_SECONDS`，默认 120 秒）。请求卡在检索/写库上直到恢复、已超过
  上限时不再调用模型，直接落 failed 并写明「本轮未执行」。
- `scripts/fault_drill.py` 数据库组新增 5 项：成功探活后 1 秒内暂停写请求仍 503、
  缓存窗口快速失败、恢复后不刷新健康检查首个请求即成功、冻结期间消息不入历史。
- 新增 5 条单测与黄金用例 `G-DB-02`；`G-DB-01` 下限 3 → 7。

### 验证（2026-12-28 二次复测）

- 真实暂停 PostgreSQL 容器（探针 17/17）：健康检查成功后 0.235 秒暂停 → 写请求
  `503` / 2.0 秒 / `database_unavailable` / `Retry-After: 3`；8 个并发写请求全部
  `503`；恢复后不刷新健康检查，首个请求 `200`；冻结期间消息未写入历史；可重复。
- SQLite：412 passed / 10 skipped；PostgreSQL 16 + pgvector + RLS：422 passed / 0 failed；
- 黄金用例集 62 条（core 51 / live 8 / model 3，20 条 P0），core 51/51 通过。

### 2026-12-29 请求截止时间收口：计时提前到 HTTP 入口

- 复测遗漏：`chat.py` 先读取会话（`get_session`）再开始计时。用真实 PostgreSQL 表锁
  把 `chat_sessions` 阻塞 3.25 秒（`CHAT_TURN_DEADLINE_SECONDS=2`）时，仍调用了 1 次模型；
  鉴权查询被锁同理。客户端 1.5 秒超时断开后，恢复时用户/助手消息都变成了 `complete`。
- 新增 `backend/app/core/request_timing.py` 的 `RequestTimingMiddleware`（纯 ASGI，不包裹
  响应体）：在 HTTP 入口把单调时钟写入 `scope["state"]`；`POST /chat/sessions/{id}/messages`
  路由把 `request_started` 传入 `chat_service.send_message()`；服务层被直接调用时退化为
  进入函数时刻。
- 进入模型调用前的检查改为对比 `started_at`，覆盖鉴权、会话读取、检索、写库的全部等待；
  超过上限时不再调用模型，回合落 `failed` 并写明「本轮未执行」。
- 单测：原截止时间用例改为模拟 `chat_sessions` 读取阻塞；新增「检索等待计入截止时间」
  「鉴权查询等待计入截止时间（时间戳必须来自 HTTP 入口）」两条；`G-DB-02` 下限 5 → 7。
- 真实 PostgreSQL 表锁复验 26/26：`chat_messages` / `chat_sessions` / `users` 各锁 3.25 秒，
  模型调用均为 0；客户端 1.5 秒超时断开后消息落 `failed` 且模型 0 次；被拦下后同一会话
  仍可继续正常对话。

### 2026-12-29 前端重设计：OpenDesign · IBM 企业级克制

依据 OpenDesign MCP（opendesign.cc）的导演协议与真实参考 `ibm`（`get_design_system` +
`DESIGN_SPEC` + 设计包截图）重写共享设计层，全站换用 IBM 设计语言：

- **令牌**：浅色 `:root` 为 IBM Gray 10 `#F4F4F4` 画布 / `#FFFFFF` 卡片 / `#161616` 墨色 /
  唯一强调与主行动 `#0F62FE`（Blue 60）；状态色 Green 60 / Yellow 80 / Red 60；
  深色覆盖改为 IBM Gray 100 派生（`#161616` / `#262626` / `#78A9FF` / `#42BE65` / `#FF8389`）。
- **字体**：IBM Plex Sans 承担展示与正文（大标题 400 字重、负字距），IBM Plex Mono 管数据；
  全局标题默认 500，移除 700/600/650 字重（未打包，避免合成假粗体）。
- **形**：圆角 4 / 8 / 12 / 80，控件 36 / 30 / 44，行高 46 / 36，内容宽 1280；
  卡片与输入框去掉投影，改为 1px 硬线；聚焦改为 1px 边框 + 1px 内描边（IBM 2px 焦点）。
- **动效**：IBM 曲线 `cubic-bezier(0.2, 0, 0.38, 0.9)`，150 / 240 / 300 / 360ms。
- **构件**：`LButton` 描边=蓝边蓝字、实心=IBM 蓝底；`LTag`/`.badge` 改 4px 圆角矩形
  （Carbon Tag）；`LStat` 数字 30px/400；`LStamp`/`LPlateName` 去旋转与切角；
  `LInput`/`LSelect`/`LTextarea` 去外发光。
- **外壳**：56px 顶条 + 44px 导航，激活项 2px 蓝色下划线；品牌标改为 2×2 网格（右下蓝）；
  头像方形；`PageHeader` 30px/400 标题 + 底部发丝线；运营台不再锁定深色，跟随共享主题。
- 新增 `docs/design-system.md`（令牌表、组件映射、机器约束），更新 `design/README.md`。

## [0.2.0] - 2026-12-26

首个公开版本。合并了产品主线与 FDE 实施部署平台分支。

### 开源与许可

- GitHub 主站上线（`zhangzhe0707/ruopu`），Issue / Pull Request / 安全报告统一走 GitHub；Gitee 作为代码镜像；
- 采用「开源核心 + 商业版」双许可：开源核心 Apache-2.0，商业版另行授权，见 `COMMERCIAL.md`；贡献者协议见 `CLA.md`；
- 项目官网与文档门户上线 GitHub Pages（`site/`），包含能力、架构、部署、许可与文档入口；
- FDE 实施平台、六阶段部署引擎、离线安装与运维文档全部随开源核心公开。

### 新增

- **FDE 实施部署平台**：
  - 六阶段实施台账（评估 → 配置 → 部署 → 验收 → 交付 → 运维交接），阶段推进必须携带证据，支持回退留痕；
  - 后端 `/api/fde/*`（18 个端点、8 张表，PG / SQLite 双方言迁移），实施令牌限项目范围且可吊销，事件按 `event_id` 幂等，证据包 SHA256 校验；
  - 运营台「实施」域：台账列表、项目详情时间轴与部署视图、新建向导、验收看板；
  - `tools/fde/fde.py` 实施 CLI（仅 Python 标准库，stdout 单 JSON，退出码固定，密钥打码，断网自动落证据包）；
  - `scripts/deploy_engine.sh` 六阶段可重入部署引擎：预检 / 制品 / 数据层 / 应用层 / 入口层 / 验证，支持 `--plan`、`--from`、`--resume`、`--rollback`、`--upgrade`、`--profile-only`；`deploy_up.sh` 保留为兼容薄壳；
  - 目标机画像与适配：端口冲突避让、非 root 端口下限、代理构建期+运行期注入、无 python3 回退、双机数据节点 override、国产化 OS 静态识别；
  - 交付判据：`eval` 评测门禁（绝对阈值 + 基线不退化 + 误拒率守门）、`guardrails` 四层护栏体检、需求确认单与变更记录模板。
- **安全加固**：口令策略贯通注册/初始化/成员创建；登录防爆破（账号 + IP 双阈值）；失败登录审计；审计读取/导出限 admin；私有化隐藏 `/api/docs`；Webhook 幂等与异步索引；部门 ACL；熔断写权限收紧。
- **检索与评测**：拒答改用「查询词覆盖率 + 绝对余弦相似度」（融合分按查询内归一化，不能用于拒答）；后台索引续跑，只补缺失向量；金标准评测集与 fact coverage 打分；重排 A/B。
- **质量资产**：`golden/` 黄金用例集（60 条，core/live/model 三层，发版前最小可信集）；五道设计审计（主题、无障碍、界面质量、动效、弹层作用域）；租户过滤静态检查、数字漂移门禁、国际化棘轮。
- **部署与运维**：私有化与 SaaS 双形态；离线安装包；备份恢复；故障演练；升级与自动回滚；快照校验。
- **文档**：公开文档包（架构、部署、配置、安全、运维、开发、API、FDE 实施手册、用户使用手册 12 篇）。
- **合规**：Apache-2.0 `LICENSE` 与 `NOTICE`；`CONTRIBUTING`、`SECURITY`、`CODE_OF_CONDUCT`、`ROADMAP`。

### 变更

- 版本号统一为 `0.2.0`；部署入口为六阶段引擎（旧参数与默认行为保持兼容）。
- `docs/` 只保留公开文档；内部过程与验收材料不再随仓库发布。

## [0.1.2] - 2026-12-03

- 端到端第二轮修复：审计越权、失败登录审计、伪造文档 500、检索按钮竞态。
- 安全修复：弱口令策略、登录限速、失败审计、接口文档暴露面收敛。
- 体验修复：知识上下文截断、任务状态长期「进行中」、脚本行尾。

## [0.1.1] - 2026-12-02

- 系统测试安全修复版本。

## [0.1.0] - 2026-11-26

- 首个可交付版本：多租户控制面、Agent 运行时（DSH）、知识库与 RAG、流程编排、多智能体、可观测、计费、私有化部署与离线安装。
