# Ruopu 运维手册（单实例生产）

本手册覆盖**单实例**部署的日常操作：部署、配置与密钥、备份恢复、故障处置、回滚、值班与升级。
本手册中的数字都来自实测（脚本与日志在 `tmp/evidence/`），不是估算。

多副本（跨机器）不在本手册范围内：现有验证只证明「同一台机器上两个运行时分片共享会话」，
跨机器的网络分区、时钟偏差、连接数上限都未验证。

---

## 1. 部署

### 1.1 前提

| 项 | 要求 | 检查命令 |
| --- | --- | --- |
| Docker | 24+（需 BuildKit） | `docker version` |
| Compose | v2 | `docker compose version` |
| 磁盘 | ≥ 10 GB（镜像约 3.5 GB + 数据） | `df -h` |
| 网络 | 能访问 pip / npm 镜像（首次构建） | 见 1.5 |

### 1.2 一条命令部署

```bash
cd /path/to/ruopu
bash scripts/deploy_up.sh                  # 默认 private（单客户私有化）
SERVER_NAME=agent.corp.local bash scripts/deploy_up.sh    # 指定域名
bash scripts/deploy_up.sh --saas                            # 多租户 SaaS（含运营台）
bash scripts/deploy_up.sh --allow-stub                      # 暂无模型，先装起来
bash scripts/deploy_up.sh --skip-build                      # 镜像已就绪（离线安装走这条）
```

脚本做七件事：生成 `.env.deploy`（随机密钥、权限 600）→ 生成/复用 TLS 证书 → 配置预检
→ 构建镜像 → 启动 → 等就绪 → 行级安全自检 → 容器端到端验收。
**任何一步失败都会以非零退出码结束**，不会留下「半起」的状态不管。

实现是六阶段可重入引擎（`scripts/deploy_engine.sh`，`deploy_up.sh` 只是转发）：
预检 → 制品 → 数据层 → 应用层 → 入口层 → 验证。四个运维用的开关：

```bash
bash scripts/deploy_up.sh --plan              # 只打印六阶段计划与指纹，不动任何东西
bash scripts/deploy_up.sh --resume            # 从上次失败的阶段续跑，其后阶段一律重跑
bash scripts/deploy_up.sh --from data         # 从指定阶段开始（改过迁移或换了镜像时用）
bash scripts/deploy_up.sh --rollback latest   # 回到某个快照并重新验收
```

每次运行的证据都在 `fde/state/runs/<run>/`：`journal.jsonl`（逐阶段耗时、退出码、日志摘要）、
`logs/<stage>.log`（原始日志）、`report.md`（人读报告，失败时同样会写，含失败阶段与续跑命令）。
每个会改动系统的阶段跑之前都会做一次快照（配置、证书、渲染产物、镜像 tag，默认连数据备份），
保留最近 5 份，可用 `FDE_KEEP_SNAPSHOTS` 调整。

两种形态的组件集合不同（私有化不部署运营台、不监听 8444、关闭自助注册、
安装时自动创建首个管理员）。离线安装（内网无 registry）见
[deployment.md](deployment.md)，它调用的是同一个脚本，只多一步 `docker load`。

实测（2026-11-26）：私有化全新部署 **16 PASS / 0 FAIL / 1 SKIP**（SKIP 为运营台，设计如此），
离线包安装同样 16/0/1；SaaS 形态 14/14。两者都含真实模型对话（`channel=dsh`）。

实测（2026-12-01，六阶段引擎）：私有化 `--from preflight --skip-build --allow-stub`
**15 PASS / 0 FAIL / 2 SKIP**，两处 SKIP 分别是「运营台（私有化不交付）」与
「真实模型对话（`ALLOW_STUB=1` 主动跳过）」。同一天不加 `--allow-stub` 的运行是
**15 PASS / 1 FAIL**：模型通道余额不足，对话回落到 `channel=fallback` 且回答为空，
验证阶段如实判失败而不是把桩结果记成通过——这正是 `--allow-stub` 存在的意义：
桩安装可以装起来用，但**不能**当成交付证据。

### 1.3 部署后核对

```bash
curl -s http://127.0.0.1:3000/api/health          # 期望 200，database.dialect=postgresql
curl -kfsS https://127.0.0.1:8443/api/health      # 期望 200（自签证书）
docker compose --env-file .env.deploy -f deploy/docker-compose.yml ps   # 全部 healthy
```

运营台入口 `http://<host>:3001`，账号见 `.env.deploy` 的 `PLATFORM_OPERATOR_EMAIL`，
口令在 `deploy/secrets/ops_password.txt`（权限 600）。

交付实施台账（FDE）另有一份冒烟，只在 SaaS 形态下可跑（它需要平台运营员）：

```bash
python3 scripts/fde_smoke.py            # 默认读 .env.deploy 与 deploy/secrets
```

19 项断言覆盖这个模块的三条硬规则，而不是"接口能不能连上"：无证据推进被拒（422）、
必检项未完成时推进被拒（409）、跳段被拒（409）、实施令牌只能在本项目内开运行与上报事件、
吊销后立即失效（401）、普通租户管理员访问一律 403。改坏其中任何一条，这份冒烟就该变红。

### 1.4 服务与端口

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| web（租户端） | 3000 | nginx 托管静态页 + 反代 `/api/` |
| ops-web（运营台） | 3001 | 同上，独立前端 |
| edge（TLS） | 8443 / 8444 / 8088 | 租户端 / 运营台 / HTTP 跳转 |
| postgres | 不对外 | 仅 compose 内网 |
| backend / agent-runtime | 不对外 | 仅内网，靠健康检查互相依赖 |

### 1.5 构建失败怎么办

构建容器访问包索引比宿主机更容易抖，表现为 `ETIMEDOUT` / `ReadTimeout`。脚本已内置两条兜底：

| 现象 | 脚本行为 | 手工排查 |
| --- | --- | --- |
| 后端 pip 超时 | 优先用 `vendor/wheels` 离线安装（有 wheelhouse 时完全不联网） | `bash scripts/fetch_wheels.sh` 重新生成 |
| 运行时 npm 超时 | 自动改用 `scripts/build_runtime_offline.sh`（用仓库已装的 node_modules） | 同上，或 `docker compose build agent-runtime` 观察具体包 |
| 前端 npm 超时 | 自动重试 3 次 | 仍失败时手工 `docker compose build web` 看日志 |
| 报错 `all predefined address pools have been fully subnetted` | 自动清理悬空网络后重试 | `docker network prune -f`（只删未被容器使用的网络） |

### 1.6 脚本报 `syntax error near '${\r'`

行尾是 CRLF。Windows 上 `core.autocrlf=true` 会把 `.sh` 检出成 CRLF，在 WSL/Linux 里
bash 解析到函数体时才报错，指向的行看着像语法写错，实际是每个行尾多了一个 `\r`。
Dockerfile 的 `RUN` 续行同样会中招。

```bash
bash scripts/fix_eol.sh --check   # 只报告哪些文件是 CRLF
bash scripts/fix_eol.sh           # 归一化为 LF
```

仓库根的 `.gitattributes` 已把文本文件钉成 `eol=lf`，预检阶段也会自动归一化
`scripts/` 与 `deploy/` 下的脚本，离线包在打包前同样会归一化——所以这个坑只在
「用 Windows 编辑器改完直接拿去 Linux 跑」时才会遇到。

---

## 2. 配置与密钥

### 2.1 密钥清单

`.env.deploy`（权限 600，已在 `.gitignore`）：

| 变量 | 用途 | 轮换影响 |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | 数据库所有者（仅迁移用） | 需同时改库口令，否则迁移失败 |
| `RUOPU_APP_PASSWORD` | 应用角色 `ruopu_app` | 需重跑 `pg_rls_setup.py` |
| `INTERNAL_SERVICE_TOKEN` | 后端 ↔ 运行时内部调用 | 两端需同时重启 |
| `JWT_SECRET` | 登录令牌 | **所有用户需重新登录** |
| `RUOPU_CREDENTIAL_KEY`（可选） | 租户 BYOK 凭据加密主密钥 | 未配置时由 `JWT_SECRET` 派生，**轮换 JWT_SECRET 会导致已存凭据解不开** |
| `LLM_API_KEY` | 平台模型通道 | 换 key 后重启 backend |
| `EMBEDDING_API_KEY`（可选） | 语义检索的嵌入通道，可与对话不同供应商 | 换 key 后重启 backend；重建索引前后保持一致 |

### 2.1.1 模型通道：对话与嵌入可以分开

公网 DeepSeek（`https://api.deepseek.com/v1`）**只提供 chat，没有 `/embeddings`**。
平台因此支持把两者指向不同供应商：

| 变量 | 指向 | 说明 |
| --- | --- | --- |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 对话 | 如 `deepseek-v4-1-flash`；可用 `HAIMACLOUD_API_HOST` / `HAIMACLOUD_API_Key` 兜底 |
| `LLM_EMBEDDING_MODEL` | 嵌入模型名 | `text-embedding-v4`（1024 维） |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` | 嵌入服务，留空则沿用 `LLM_*` | `https://api.example.com/v1`（示例） |
| `LLM_INPUT_PRICE_PER_1K` / `LLM_OUTPUT_PRICE_PER_1K` | 费用折算参考单价 | 每 1K tokens，CNY；必须两项都填，租户单价可覆盖 |

Windows 开发机可以直接用用户环境变量 `HAIMACLOUD_API_HOST` / `HAIMACLOUD_API_Key`
提供对话与嵌入（`LLM_BASE_URL` / `LLM_API_KEY` / `EMBEDDING_*` 留空即可）；
显式配置的 `LLM_*` 优先于环境变量。

**费用为什么可能是 0**：平台只按价格表折算，不访问供应商账单接口。未配置平台参考价、
且租户也没有在「用量与费用」登记单价时，成本会明确显示为「未定价」。配置示例（须按
实际采购价修改，不代表任何供应商报价）：`LLM_INPUT_PRICE_PER_1K=0.002`、
`LLM_OUTPUT_PRICE_PER_1K=0.008`。页面会直接把未定价模型预填到录入对话框。

三种组合与后果：

| 组合 | 检索通道 | 说明 |
| --- | --- | --- |
| 对话+嵌入同一家（都填 `LLM_*`） | `semantic` / `hybrid` | 单供应商最省心 |
| 对话 DeepSeek 官方 + 嵌入另指一家 | `semantic` / `hybrid` | DeepSeek 无嵌入时的唯一办法 |
| `LLM_EMBEDDING_MODEL` 留空 | `keyword` | 语义检索关闭，界面显示 `channel=keyword`，答案质量明显下降 |

改完 `LLM_*` / `EMBEDDING_*` 后必须重建 backend 镜像或重启容器：

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml up -d backend
```

**余额是硬门槛**：DeepSeek 账户余额为 0 时，chat 直接返回 `402 Insufficient Balance`，
探活显示 `502 上游返回 402`，回合被记为 `failed` 且原因可读。此时检索仍可用（嵌入走另一家），
所以「能检索、不能对话」是余额不足的典型症状，不是部署故障。

### 2.2 必须遵守的三条

1. **生产不要用示例/弱口令**：`deploy_preflight.sh` 会拒绝长度 < 20 的口令与占位值。
2. **应用角色不是超级用户**：`ruopu_app` 必须 `NOSUPERUSER NOBYPASSRLS`，否则 RLS 形同虚设（超级用户会绕过所有策略）。
3. **迁移与应用分开**：`MIGRATE_ON_STARTUP=0`，迁移由 `migrate` 一次性容器用所有者身份执行。

### 2.3 TLS 与域名

默认自签证书（CN=localhost），仅用于内网/验收。正式环境替换 `deploy/tls/fullchain.pem`
与 `deploy/tls/privkey.pem` 后 `docker compose restart edge`。
`CORS_ORIGINS` 必须包含实际访问来源（含端口与协议）。

### 2.4 登录安全与接口文档

2026-12-02 的系统测试暴露了三个认证侧问题（弱口令可通过成员接口创建、登录无失败限速、
已有账号的密码错误不写审计）与一个信息暴露项（私有化实例的接口文档匿名可读）。
修复后有一组新的可调参数，默认值适用于绝大多数私有化部署：

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `LOGIN_MAX_FAILURES` | 5 | 同一账号连续失败达到该次数即锁定 |
| `LOGIN_IP_MAX_FAILURES` | 30 | 同一来源 IP 的阈值，故意放宽，避免共享出口互相连累 |
| `LOGIN_WINDOW_SECONDS` | 900 | 失败计数窗口；超过窗口未再失败即重新计数 |
| `LOGIN_LOCK_SECONDS` | 600 | 锁定时长；期间即使口令正确也返回 429 |
| `MAX_MESSAGE_CHARS` | 8000 | 单条对话消息上限，超出返回 422 |
| `API_DOCS_ENABLED` | 留空 | 留空按形态：saas 打开接口文档，private 关闭 |

几条运维须知：

1. **锁定是账号 + IP 双维度**，任一维度触发即 429，响应带 `Retry-After`（秒）。
   不存在的账号同样计数——否则「能被锁定」本身就是账号是否存在的信号。
2. **被锁定后不需要手工解锁**：等 `LOGIN_LOCK_SECONDS` 自然过期，或用只读 SQL 清计数
   （`delete from login_attempts where subject = '<账号哈希>'`）。账号哈希是
   `sha256(小写邮箱)` 的前 40 位，表里不存邮箱明文。
3. **失败登录会写租户审计**（`auth.login` / `status=failed`，详情为原因，不含口令）。
   不存在的账号没有可归属的租户，只记在 `login_attempts`，不出现在任何租户的审计页。
4. **口令策略在服务端**：至少 8 位、拒绝常见弱口令与纯数字、上限 128 位。
   注册、首次初始化、成员创建共用同一套规则；登录不校验策略（历史账号仍可登录）。
5. **私有化默认关闭 `/api/docs`、`/api/openapi.json`、`/api/redoc`**（均 404）。
   联调期需要看文档时，在 `.env.deploy` 加 `API_DOCS_ENABLED=1` 并重启 backend；
   验收完成后记得改回。

---

## 3. 备份与恢复

### 3.1 备份什么（先纠正一个常见误解）

| 数据 | 位置 | 说明 |
| --- | --- | --- |
| 租户、用户、文档元数据、分块、审计、用量 | PostgreSQL | 主数据 |
| **上传原文** | PostgreSQL `document_blobs` | **不在卷里**；只备库就够 |
| 运行时会话 | PostgreSQL `runtime_sessions`（`SESSION_STORE=postgres`） | 切回 file 后端时才落 `/data` |
| 密钥与内部令牌 | 环境变量 | 不进备份，单独保管 `.env.deploy` |

### 3.2 备份

```bash
bash scripts/backup.sh
# → backups/<UTC 时间戳>/{db.dump, data.tar.gz, manifest.txt}
```

清单含：每张关键表的行数、`schema_migrations` 数量、`document_blobs` 总字节、git 提交、文件 sha256。
默认保留 7 份（`BACKUP_KEEP`）。

### 3.3 恢复演练（在隔离环境）

```bash
bash scripts/restore.sh backups/20261126T140436Z
# 默认起独立项目 ruopu-restore（端口 3100/3101/8543），核对完由人决定是否切换
PURGE_AFTER=1 bash scripts/restore.sh backups/...   # 核对后自动清理演练环境
```

恢复流程：起库 → 建应用角色 → 清空并导入 `db.dump` → 解包数据卷 → 跑迁移与 RLS
→ 逐表比对行数与字节 → **在恢复库上起应用、以运营员身份读租户与文档**。

实测（2026-11-26，数据量：15 租户 / 16 用户 / 5 文档 / 21 会话）：

| 指标 | 实测值 |
| --- | --- |
| 恢复耗时（RTO，含核对） | **17–19 秒** |
| 逐表行数 | 10 张表全部一致 |
| 原文完整性 | `document_blobs` 452 字节，恢复后逐字节一致 |
| 迁移历史 | `schema_migrations` 8 条一致 |
| pgvector 扩展 | 0.8.7，存在 |
| 应用可用性 | 4/4（健康检查、运营员登录、租户列表、租户详情） |

**RPO 取决于备份频率**：当前没有定时备份。建议 cron 每日一次，则 RPO ≤ 24 小时；
要求更小就把 `backup.sh` 挂到小时级，并单独确认 `pg_dump` 对业务的影响（当前数据量下 < 1 秒）。

### 3.4 切回生产（人工决策）

核对通过后，把 `.env.deploy` 的 `DATABASE_URL` 指向恢复库（或把恢复库改名为生产库），
重启 backend/agent-runtime。切换前先停写入（`docker compose stop backend agent-runtime`），
避免恢复库落后于老库。

---

## 4. 故障处置（四类已演练）

演练脚本：`python3 scripts/fault_drill.py`（可 `--only runtime|backend|upstream|db`），
结果文件 `tmp/evidence/fault-drill.json`。2026-12-28 复测后数据库组把「请求失败
（含客户端 90 秒超时）」收紧为「20 秒内返回 503」，并新增 5 项缓存窗口断言
（成功探活后 1 秒内暂停仍 503、恢复后不刷新健康检查首个请求即成功、冻结期间消息
不入历史；全脚本共 27 项检查）。这些场景已用真实暂停的 PostgreSQL 容器探针
17/17 验证（见 4.4）。

### 4.1 运行时（agent-runtime）重启

| 判据 | 实测 |
| --- | --- |
| 会话是否丢 | 不丢（`runtime_sessions` 在 PostgreSQL），重启后同一会话继续，历史 assistant 消息 2 条仍在 |
| 恢复耗时 | 容器 healthy 约 10–20 秒 |
| 操作 | `docker compose restart agent-runtime`；观察 `docker compose ps agent-runtime` 为 healthy |

### 4.2 后端（backend）重启

| 判据 | 实测 |
| --- | --- |
| 令牌是否失效 | 不失效（`JWT_SECRET` 来自 env，不在进程内存） |
| 数据是否在 | 在；会话列表与详情可读 |
| 操作 | `docker compose restart backend` |

### 4.3 上游模型故障

| 场景 | 平台行为（实测） |
| --- | --- |
| 429 限流 | 回合落 `failed`，原因写「上游限流（429），未返回 Retry-After」；不伪装成功 |
| 连续 5xx | 连续 3 次失败后熔断器 `open`；熔断后**不再打上游**（上游命中数 6 → 6 不变） |
| 恢复 | 一次成功即清零复原；也可 `POST /api/diagnostics/model/breakers/<model>/reset` |

处置：查 `/api/diagnostics/model/breakers` 看 `state/failures/last_error`；确认上游恢复后
等一个成功请求或手工 reset。**不要盲目重试**——熔断存在的意义就是阻止重试放大限流。

### 4.4 数据库短暂不可用

| 判据 | 实测 |
| --- | --- |
| 健康检查 | `503`，**3.0 秒**返回（不再是挂死） |
| 写请求（发消息、工具执行…） | 每次进入业务前**实时探活**：`503` + `Retry-After: 3`，**0–2 秒**返回 |
| 成功探活后 0.2 秒内暂停 | 写请求仍 `503` / 2.0 秒（不复用 1 秒成功缓存），冻结期间消息不写入历史 |
| 并发 | 8 个并发写请求全部 `503`（`database_unavailable`） |
| 恢复 | 不刷新健康检查，首个请求即 `200`（失败结果不缓存），同一会话立即可用（不再 409） |

已知边界：数据库**进程被冻结但 TCP 仍通**时，`statement_timeout` 与 `tcp_user_timeout`
都不会触发（服务端没开始执行、内核照常 ACK）。因此应用侧在业务入口加了**可用性闸门**：
`db.ping()` 用单飞探针（同一时刻只有一条探活连接，超时即判定不可用；探针快速失败时
在剩余预算内再试一轮），`get_db()` 在拿会话前先过闸门，库不可用时直接返回
`503 database_unavailable`。

闸门的缓存口径（2026-12-28 二次复测后收紧）：

- **写请求（POST/PUT/PATCH/DELETE）不使用成功缓存**：每次进入业务前实时探活。复测曾
  发现：健康检查成功后 0.265 秒暂停数据库、再直接发消息，旧实现复用 1 秒内的成功
  探活结果穿过闸门，重新走回「挂到客户端 90 秒超时 → 恢复后旧请求跑完并占着
  in-flight 锁 → 重试 409」的老路；
- **读请求（GET/HEAD/OPTIONS）可复用 1 秒内的成功结果**，避免每个读请求都多探一次库；
- **失败结果不缓存**：数据库恢复后第一个请求直接重新探活并成功（旧实现在恢复后不刷新
  健康检查时，首个请求会先吃一个 503，等缓存过期才通）。

没有闸门时的真实故障链：请求挂到客户端 90 秒超时 → 客户端放弃，但服务端线程仍卡在
查询上 → 数据库恢复后那条请求继续跑完整回合、一直占着会话的 in-flight 锁 → 紧接着
的重试得到 `409 该会话已有回合在执行`。闸门把请求拦在业务之前，既不写用户消息，
也不占会话锁。SQLite 不做闸门（本地文件锁由 `busy_timeout` 处理）。

请求截止时间：对话请求从 **HTTP 入口** 开始计时（ASGI 层的 `RequestTimingMiddleware`
记录单调时钟，路由传入聊天服务），**进入模型调用前**检查 `CHAT_TURN_DEADLINE_SECONDS`
（默认 120 秒）。鉴权查询、会话读取、检索、写库等前置等待全部计入；请求卡在这些步骤上
直到恢复、已超过上限时不再调用模型，直接把这一轮落 `failed`（错误写明「未执行」）。
这覆盖的是「请求已通过闸门、执行过程中数据库才被冻结」的情形——那条请求仍要等到数据库
恢复才能返回，但恢复后不会再白烧一次模型。2026-12-29 复测：表锁 `chat_messages`、
`chat_sessions`、`users` 各 3.25 秒（截止 2 秒）均为 0 次模型调用；客户端 1.5 秒超时
断开后同样 0 次且消息落 failed。

处置：先看 `docker compose ps postgres`；`pause` 状态用 `unpause`；真挂了看
`docker compose logs postgres` 与磁盘空间。

### 4.5 告警建议（尚未接入监控系统）

| 指标 | 阈值建议 | 来源 |
| --- | --- | --- |
| `/api/health` 非 200 持续 1 分钟 | 告警 | 探针 |
| 容器 unhealthy 持续 2 分钟 | 告警 | `docker compose ps` |
| 熔断器 `open` 数量 > 0 | 告警 | `/api/diagnostics/model/breakers` |
| 备份任务未在 26 小时内成功 | 告警 | 备份目录时间戳 |
| `document_blobs` 增长异常 / 磁盘 > 80% | 告警 | 数据库 / 主机 |

---

## 5. 回滚

### 5.1 代码回滚

```bash
git log --oneline -5
git checkout <上一个稳定提交>
bash scripts/deploy_up.sh            # 重建并重启；迁移是幂等的，重复执行无副作用
```

镜像也可按 tag 回退：`docker tag ruopu-backend:<旧> ruopu-backend:latest` 后 `up -d`。
**注意**：回滚代码不会回滚数据库结构。新增列是向后兼容的（只加不改），回滚通常安全；
若新版本做过破坏性变更（删列/改语义），必须同时用 3.3 的备份恢复。

### 5.2 配置回滚

`.env.deploy` 改动前先 `cp .env.deploy .env.deploy.bak-$(date +%s)`；回滚后
`docker compose up -d` 让新配置生效（后端读环境变量，必须重启容器）。

### 5.3 完全回退到空环境

```bash
bash scripts/deploy_down.sh            # 停服务，保留数据
bash scripts/deploy_down.sh --purge    # 连卷一起删（不可恢复，先确认备份）
```

### 5.4 引擎升级与自动回滚（已实测）

引擎自带升级路径，不必手工 `git pull` + 重建：

```bash
bash scripts/deploy_up.sh --upgrade     # 预备份 → 快照 → 迁移 → 应用层 → 验证
```

顺序是：先把数据库与数据卷备份到 `fde/state/upgrade-backups/<运行ID>/`，再在 artifacts 阶段
之前打快照（记下当前镜像 tag），然后重建镜像、跑迁移、重启应用与入口、端到端验收。

**失败会自动回滚**：任一阶段失败，引擎回滚到升级前的快照——恢复配置、证书、入口渲染产物与
镜像 tag，重新起服务并再跑一遍验收，退出码 4。报告 `fde/state/runs/<运行ID>/report.md`
的“失败处置”里会写明回了哪个快照、回滚后是否通过验收。

2026-12-01 实跑数据（私有化形态）：正常升级六阶段约 42 秒；坏版本（启动即崩）在应用层 7.6 秒
被判失败，回滚后验收 15 项全过、耗时 2.8 秒；升级前 49 篇文档/49 个分块逐条完好。

两条必须记住的边界：

- **自动回滚只回代码与配置，不回数据库**。迁移是只加不改，回滚通常安全；若这一版做过破坏性
  变更（删列、改语义），要显式连数据一起退：
  `bash scripts/deploy_up.sh --rollback <快照ID> --rollback-data`。
- **升级中途失败的现场，先看报告再动手**。报告在 `fde/state/runs/<运行ID>-report.md`，
  目录里的 `journal.jsonl` 记录了每个阶段的状态、耗时与退出码。

---

## 6. 值班与升级

| 角色 | 职责 | 联系方式 |
| --- | --- | --- |
| 一线值班 | 看告警、执行本手册 4.x 的处置、收集日志 | 待填 |
| 二线（平台） | 数据库/模型网关/运行时问题 | 待填 |
| 决策人 | 是否切换恢复库、是否回滚发布 | 待填 |

**升级判据**：健康检查 5 分钟内未恢复、数据丢失风险、需要切库或回滚代码 —— 直接升级到二线/决策人。

**收集什么**：`docker compose ps`、`docker compose logs --tail=200 backend agent-runtime`、
`/api/health`、`/api/diagnostics/model/breakers`、故障前后 10 分钟的审计记录。
**不要**粘贴 `.env.deploy` 或任何密钥。

---

## 7. 未覆盖与已知边界

| 项 | 现状 |
| --- | --- |
| 多副本 / 跨机器 | 未验证（分片只在同机两进程验证过） |
| 客户真实 IdP 的授权码流程 | 未验证（Dex 只验证了密码模式 + JWKS 验签） |
| 客户语料与题库 | 未接入；120 问金标准集是仿真语料 |
| 上游真实限流阈值 | 未观测到（12/30 并发均 200） |
| 定时备份 | 未配置（脚本已就绪，需挂 cron） |
| 监控告警 | 未接入（4.5 是建议阈值） |
| 数据库进程冻结型故障 | 健康检查 3 秒、写请求实时探活 0–2 秒返回 503（成功缓存窗口已关闭）；冻结期间已在执行的请求仍会等到恢复，恢复后不再调用模型（截止时间），根治需主机/编排层 watchdog |
