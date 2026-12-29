# 配置

完整样板见仓库根 [`.env.example`](../.env.example)。复制为 `.env` 后填写。

## 1. 读取顺序与约定

- 配置文件读取顺序：工程根 `.env` < 进程环境变量；
- 设 `RUOPU_SKIP_ENV_FILES=1` 可完全不读 `.env`（离线测试用，避免本机真实凭据被用例带上游）；
- 生产（容器）部署使用 `.env.deploy`，由部署引擎 `scripts/deploy_up.sh` 生成，权限 600，**不入库**；
- Compose 里所有密钥都用 `${VAR:?}` 声明，缺一个就在 `compose up` 阶段失败，不存在默认口令；
- 布尔值：`1/true/yes/on` 为真；留空按「未设置」处理，使用默认值。

## 2. 基础

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SALES_MODE` | `saas` | `saas`（多租户、可自助开通）\| `private`（单租户私有化、关闭注册） |
| `APP_ENV` | `development` | 运行环境标识 |
| `LOG_LEVEL` | `INFO` | 日志级别 |
| `CORS_ORIGINS` | 本地 5173 | 允许的浏览器来源，逗号分隔 |

## 3. 数据库与检索

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 空（用 SQLite） | PostgreSQL：`postgresql+psycopg://用户:口令@主机:端口/库` |
| `SQLITE_PATH` | `data/ruopu.db` | 本地 SQLite 路径 |
| `RLS_ENABLED` | `0` | PostgreSQL 行级安全；开启步骤见 [security.md](security.md) |
| `MIGRATE_ON_STARTUP` | `1` | 最小权限部署置 `0`，迁移由单独步骤执行 |
| `EMBEDDING_DIM` | `1024` | 向量维度，必须与嵌入模型一致 |
| `EMBED_BATCH_SIZE` | `10` | 单次嵌入请求条数（上游常有硬上限） |
| `EMBED_CONCURRENCY` | `4` | 分批嵌入并发度 |
| `EMBED_TIMEOUT_SECONDS` | `30` | 单批嵌入超时 |
| `INDEX_INLINE_MAX_CHUNKS` | `120` | 超过该块数的文档走后台索引（上传立即返回 202） |
| `RERANK_MODE` | `rules` | `rules` \| `model` \| `auto` |

## 4. 模型接入

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LLM_BASE_URL` | 空 | OpenAI 兼容端点（写到 `/v1` 这一级） |
| `LLM_API_KEY` | 空 | 平台模型密钥（只在后端网关使用） |
| `LLM_MODEL` | 空 | 对话模型名 |
| `LLM_EMBEDDING_MODEL` | 空 | 嵌入模型名；不填则检索回落关键词 |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` | 空 | 嵌入服务与密钥；留空沿用 `LLM_*` |
| `LLM_TIMEOUT_SECONDS` | `120` | 上游请求超时 |
| `LLM_INPUT_PRICE_PER_1K` / `LLM_OUTPUT_PRICE_PER_1K` | 空 | 平台默认模型的参考单价（每 1K tokens）；两项都填才生效；不是上游账单的自动同步 |
| `LLM_PRICE_CURRENCY` | `CNY` | 平台参考价币种 |

Windows 开发机可以用用户环境变量 `HAIMACLOUD_API_HOST` 与 `HAIMACLOUD_API_Key`
（变量名大小写不敏感，`HAIMACLOUD_API_KEY` 同样识别）作为 `LLM_BASE_URL` /
`LLM_API_KEY` 的兜底别名：仅当对应 `LLM_*` 为空时生效，显式配置永远优先。主机只写域名时
会自动补 `https://` 与 `/v1`；嵌入服务未单独配置时一并沿用。
注意：用户环境变量只对修改后新启动的进程生效，已打开的终端或之前启动的服务需要重开。

`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` 三项不配齐时以**桩通道**启动（`channel=stub`），
可用于离线演示，但对话不产生真实模型结果，不能作为交付证据。

费用折算的默认参考价只来自显式配置的 `LLM_*_PRICE_PER_1K`，系统不会凭模型名猜测价格。
租户在「用量与费用 → 单价」登记的单价优先于平台参考价；两者都没有时用量照常累计，
成本显示为 0 并明确标记「未定价」。

## 5. 安全与认证

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `JWT_SECRET` | 自动生成 | 令牌签名密钥；留空则首次启动生成并写 `data/.secret_key` |
| `TOKEN_TTL_SECONDS` | `43200` | 登录令牌有效期 |
| `INTERNAL_SERVICE_TOKEN` | 自动生成 | 后端与运行时内部调用凭据 |
| `API_DOCS_ENABLED` | 按形态 | `saas` 默认开、`private` 默认关；也可显式 `1` / `0` |
| `LOGIN_MAX_FAILURES` | `5` | 单账号连续失败锁定阈值 |
| `LOGIN_IP_MAX_FAILURES` | `30` | 单一来源 IP 阈值 |
| `LOGIN_WINDOW_SECONDS` | `900` | 失败计数窗口 |
| `LOGIN_LOCK_SECONDS` | `600` | 锁定时长 |
| `MAX_MESSAGE_CHARS` | `8000` | 单条消息字符上限 |
| `RUOPU_CREDENTIAL_KEY` | 空 | BYOK 租户密钥的加密密钥 |
| `PLATFORM_OPERATOR_EMAIL` / `PLATFORM_OPERATOR_PASSWORD` | 空 | 平台运营员引导（仅 saas） |
| `PRIVATE_OWNER_EMAIL` | 空 | 私有化归属租户的 owner 邮箱锚点 |

## 6. 配额与上传

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `MAX_UPLOAD_MB` | `32` | 单个上传文件大小上限 |
| `DEFAULT_MONTHLY_TOKEN_LIMIT` | `2000000` | 新租户月度 token 配额 |
| `DEFAULT_RPM_LIMIT` | `120` | 新租户每分钟请求上限 |

## 7. 运行时与会话

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BACKEND_HOST` / `BACKEND_PORT` | `127.0.0.1` / `8080` | 后端监听地址 |
| `WEB_PORT` / `OPS_PORT` | `5173` / 运营台端口 | 开发前端端口（部署形态用 `.env.deploy` 里的 3000/3001） |
| `RUNTIME_PORT` | `8090` | 共享运行时地址端口 |
| `RUNTIME_URL` | 由 `RUNTIME_PORT` 推导 | 共享池运行时地址 |
| `RUNTIME_SHARD_URLS` | 空 | 逗号分隔的共享池分片地址，按租户哈希固定分片 |
| `RUNTIME_DEDICATED_URLS` | 空 | 独享实例映射（JSON：`tenant_id -> base URL`） |
| `RUNTIME_MAX_TENANTS` | `8` | 常驻运行时上限，超出按最久未用回收 |
| `SESSION_STORE` | `file` | `file` \| `sqlite`（容器部署常用 `postgres`） |
| `TURN_HEARTBEAT_MS` | `2000` | 回合心跳间隔 |
| `TURN_STALE_SECONDS` | `180` | 回合悬挂判定阈值 |
| `TENANT_MAX_CONCURRENCY` | `2` | 每租户同时进行回合计上限（超出 429 `tenant_busy`） |
| `TURN_TIMEOUT_MS` | `90000` | 单回合硬超时 |
| `TURN_MAX_OUTPUT_BYTES` | `4194304` | 单回合输出上限 |
| `CHAT_TURN_DEADLINE_SECONDS` | `120` | 对话请求从 HTTP 入口到进入模型调用前的等待上限（含鉴权、会话读取、检索、写库）；超过即视为客户端已放弃，不再调用模型 |

## 8. 可选能力

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SANDBOX_EXECUTOR` | `auto` | `auto` \| `docker` \| `none`；沙箱相关还有 `SANDBOX_IMAGE`、`SANDBOX_TIMEOUT_SECONDS`、`SANDBOX_MEMORY`、`SANDBOX_CPUS`、`SANDBOX_RETENTION_DAYS` |
| `OCR_PROVIDER` | 空 | 不配置时扫描件明确返回 422；OCR 相关还有 `OCR_LANG`、`OCR_TESSDATA_DIR`、`OCR_DPI` 等 |
| `SANDBOX_DOCKER_DISTRO` / `OCR_WSL_DISTRO` | 空 | Docker / tesseract 装在 WSL 时指定发行版 |

## 9. 部署形态专用（`.env.deploy`）

容器部署由 `scripts/deploy_up.sh` 生成 `.env.deploy`，除上面的 `LLM_*`、`EMBEDDING_*` 等之外，还有：

| 变量 | 说明 |
| --- | --- |
| `SERVER_NAME` | 入口域名（TLS 证书 CN / 入口渲染） |
| `WEB_PORT` / `TLS_PORT` / `HTTP_REDIRECT_PORT` / `OPS_PORT` / `TLS_OPS_PORT` | 入口端口；冲突时引擎自动避让并写 `fde/state/port-map.json` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | 数据层凭据（随机生成） |
| `ALLOW_STUB` | `1` 时允许桩模式部署（对话记 SKIP，不算交付证据） |
| `HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY` / `PIP_INDEX` / `NPM_REGISTRY` | 内网代理与镜像源（引擎在构建期与运行期同时注入） |

私有化目标机适配（非 root、端口避让、代理、双机数据节点）的完整说明见 [deployment.md](deployment.md) 与 [fde.md](fde.md)。
