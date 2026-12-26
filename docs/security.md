# 安全

本文说明 Ruopu 的安全模型与上线前的必要动作。漏洞报告渠道见仓库根的 [SECURITY.md](../SECURITY.md)。

## 1. 支持版本

| 版本 | 安全更新 |
| --- | --- |
| 0.2.x | 支持 |
| < 0.2.0 | 不支持，请升级到 0.2.0 或更高版本 |

## 2. 租户隔离

多租户是平台的硬约束，采用「请求上下文 + 查询强制过滤 + 数据库 RLS + 静态门禁」四道防线：

1. **租户上下文**：鉴权后把租户与用户绑定在 `Session.info`（FastAPI 同步依赖跑在线程池，不能依赖 `ContextVar`）；
2. **仓储层强制过滤**：查询必须显式带 `tenant_scope`，否则不出结果；
3. **PostgreSQL 行级安全（RLS）**：按租户策略过滤，应用角色为普通角色；
4. **静态棘轮**：`scripts/check_tenant_filters.py` 阻止新增缺少租户过滤的查询。

跨租户运营台使用独立的平台运营员身份（`require_platform_operator`），普通租户管理员访问运营台接口一律 403。

### 启用行级安全（生产建议）

RLS 只在 PostgreSQL 上生效，默认关闭。启用步骤：

```bash
# 1) 以库所有者身份建最小权限角色、授权、应用策略（可加 --migrate 先跑迁移）
DATABASE_URL='postgresql+psycopg://ruopu:<owner_pw>@127.0.0.1:5433/ruopu' \
  RUOPU_APP_PASSWORD='<app_role_pw>' \
  .venv/bin/python scripts/pg_rls_setup.py --apply --migrate

# 2) 应用改用普通角色，并关闭启动迁移（普通角色无建表权限）
DATABASE_URL=postgresql+psycopg://ruopu_app:<app_role_pw>@127.0.0.1:5433/ruopu
RLS_ENABLED=1
MIGRATE_ON_STARTUP=0
```

注意：

- `SUPERUSER` / `BYPASSRLS` 角色会无条件绕过策略（连 `FORCE` 也拦不住），「开了 RLS 却仍用安装账号连接」等于没开；
- 新增带 `tenant_id` 的表后，需要重跑 `scripts/pg_rls_setup.py --apply` 才会生成对应策略；
- 部署引擎的 `data` 阶段会自动做 RLS 自检（`RLS_ENABLED=1` 时）。

### 租户过滤基线复核（40 处，2026-12-26）

`scripts/check_tenant_filters.py` 的棘轮基线里保留了 40 个「没有显式 tenant_id 条件」的调用点
（35 条说明，见 `scripts/tenant_filter_baseline.json`）。逐条复核后的结论：

| 类别 | 处数 | 依据 | 结论 |
| --- | ---: | --- | --- |
| 文档子表（`doc.py`：块、表格、版本、OCR 页、导入项、生命周期、质量） | 18 | 入口先经 `_document()` 按 `tenant_id` 取文档，子表按 `document_id` 读取 | 父对象已鉴权 |
| 工作流（`flow.py`：版本、发布、人工任务、签核、运行） | 11 | `_workflow` / `_task` / `_state` 校验 `tenant_id`；发布与运行只引用本租户记录 | 父对象已鉴权 |
| 会话消息（`chat.py`：详情、增量回放） | 2 | `get_session()` 同时限定 `tenant_id` 与 `user_id` | 父对象已鉴权 |
| 数据源（`datasource.py`） | 2 | `receive_inbound` 以不可猜的 Webhook 令牌定位接入点后**显式绑定该租户上下文**；`replay_dead_letter` 的死信先按 `tenant_id` 过滤 | 设计内，需保护 Webhook 令牌 |
| 其余（`extensions.decide`、`governance.regenerate`、`knowledge.delete_document`、`observability.feedback_overview`、`orchestration.run_workflow`、`rag.reindex`、`rag.locate`） | 7 | 审批单 / 会话 / 文档 / 反馈 / 运行记录均已按 `tenant_id` 过滤或校验后再按主键取子对象 | 父对象已鉴权 |

复核未发现可直接越权的路径；唯一的「全局入口」是 Webhook 接入点（按设计如此）。
数据库层兜底由 `backend/tests/test_rls_runtime.py` 验证，除原有 6 条外新增：

- `test_child_tables_have_no_cross_tenant_rows_even_without_where`：租户甲对 `chat_messages` / `chunks`
  做**不带 WHERE** 的裸查询，也只能读到自己的行（RLS 兜底，不依赖应用 SQL）；
- `test_cross_tenant_child_resource_endpoints_return_404_under_rls`：拿到别家的会话 / 文档 ID，
  会话详情、事件回放、文档详情、块、版本、生命周期全部 404，同一 ID 对本租户仍 200。

这 10 条 RLS / pgvector 用例在 SQLite 下跳过，由 GitHub Actions 的 `pg-rls` 作业
（`pgvector/pgvector:pg16` + 最小权限角色 `ruopu_app`）与 `ci.sh` 的
`RUOPU_TEST_DATABASE_URL` 模式在真实 PostgreSQL 上执行。

## 3. 认证与账号安全

- **凭据类型**：`Authorization: Bearer <access_token>`（登录换取）或 `X-API-Key: <租户 API Key>`；API Key 可停用/吊销，立即生效；
- **口令策略**：8–128 字符，拒绝常见弱口令与纯数字；所有设置口令的入口共用同一策略（注册、初始化、创建成员）；
- **登录防爆破**：同一账号连续失败达到 `LOGIN_MAX_FAILURES`（默认 5）锁定 `LOGIN_LOCK_SECONDS`（600 秒）；同一来源 IP 阈值更宽（默认 30）；不存在的账号同样计数，避免成为账号枚举信号；
- **多因素**：支持 TOTP；支持外部 OIDC 单点登录（验签、受众、密钥轮换）；
- **私有化形态**：关闭自助注册；首个管理员只能在系统内零账号时初始化一次；登录失败也写审计。

接口文档开关：`/api/docs`、`/api/openapi.json` 默认按形态决定（`saas` 开、`private` 关），
需要时用 `API_DOCS_ENABLED=1` 显式打开。

## 4. 授权与治理

- **角色**：`owner` / `admin` / `member`；密级上界默认 `owner=secret`、`admin=confidential`、`member=internal`；
- **高风险动作审批**：高风险工具调用先进入待审批队列，批准后执行，拒绝即终止；
- **安全规则**：`/api/admin/safety-rules` 维护拦截规则并可试算；
- **审计**：关键动作写审计（登录、成员、模型配置、审批、导出等）；审计读取与导出要求 admin；
- **容器沙箱**：默认 `SANDBOX_EXECUTOR=auto`（有 Docker 才执行，否则明确回报「未执行」）；执行时断网、只读根、非 root、限内存与 CPU、超时回收。

## 5. 密钥与配置

- 生产配置在 `.env.deploy`（由部署引擎生成，权限 600，不入库）；
- `JWT_SECRET`、`INTERNAL_SERVICE_TOKEN`、数据库口令由部署引擎随机生成，**没有默认值**；Compose 用 `${VAR:?}` 强校验；
- 平台模型密钥只在后端模型网关使用，Agent 运行时从不持有；
- 租户自带模型密钥（BYOK）以加密形式存库，字段用 `RUOPU_CREDENTIAL_KEY` 加密，接口只返回掩码；
- 请求校验失败返回 422 时只保留 `type` / `loc` / `msg`；请求体原文（`input`、`ctx`）不会回显，
  避免未声明的 `secret`、`api_key` 等字段进入响应或日志；
- `.env` / `.env.deploy` / `data/` / 证书目录 / `backups/` 都在 `.gitignore` 内，不入库；
- 升级前备份 `.env.deploy` 与证书；泄露后立即轮换对应密钥并重启相关服务。

## 6. 传输与入口

- `private` 形态默认自签证书（CN=localhost），仅适用于内网；正式环境替换 `deploy/tls/fullchain.pem` 与 `privkey.pem`；
- `edge` 做 TLS 终止、HTTP 跳转与反向代理；`web` / `ops-web` 的 nginx 同样配置安全响应头（视部署模板）；
- 上传与请求体有上限（`MAX_UPLOAD_MB`、`MAX_MESSAGE_CHARS`）；CORS 由 `CORS_ORIGINS` 控制；
- 反向代理 / 网关后部署时，只暴露 `edge` 端口（默认 80 / 443 映射到 8088 / 8443）。

## 7. 上线前检查清单

- [ ] 修改默认管理员口令，确认首次初始化已完成且自助注册关闭（private）；
- [ ] `.env.deploy` 权限 600，未进入版本库；
- [ ] 数据库应用角色为普通角色，RLS 已应用且 `RLS_SELF_CHECK` 通过（见 [deployment.md](deployment.md)）；
- [ ] `/api/docs` 在私有化形态下确认关闭；
- [ ] 证书已替换为正式证书；防火墙只放行入口端口；
- [ ] 备份与恢复已演练（`scripts/backup.sh` / `scripts/restore.sh`）；
- [ ] 模型密钥、BYOK 加密密钥（`RUOPU_CREDENTIAL_KEY`）单独保管；
- [ ] 审计导出权限验证：member 访问审计返回 403。
