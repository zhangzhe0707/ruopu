# 接口约定

所有业务接口挂在 `/api` 之下（健康检查 `/api/health`、免登录元信息 `/api/meta`）。
交互式文档（`/api/docs`、`/api/openapi.json`）默认按形态开关：`saas` 打开、`private` 关闭；
可用 `API_DOCS_ENABLED=1` 显式打开。接口以 OpenAPI 描述为准，本文只给分组与约定。

## 1. 鉴权

| 方式 | 请求头 | 说明 |
| --- | --- | --- |
| 登录令牌 | `Authorization: Bearer <access_token>` | `POST /api/auth/login` 换取 |
| 租户 API Key | `X-API-Key: <key>` 或 `Authorization: ApiKey <key>` | 可在 `/api/auth/api-keys` 创建 / 吊销 |
| 实施令牌（仅 FDE CLI） | `X-FDE-Token: <token>` | 限项目范围、可吊销；见 [fde.md](fde.md) |
| 平台运营员 | 运营台登录令牌 | 运营台接口与 `/api/fde/*` 管理端要求平台运营员身份 |
| 内部服务令牌 | `X-Internal-Token` | 仅后端 ↔ agent-runtime 之间使用 |

## 2. 响应与错误

成功响应为 JSON；错误响应统一为：

```json
{"error": {"code": "validation_error", "message": "……", "detail": {}}}
```

常见状态码：`400` 参数/业务错误、`401` 未认证、`403` 越权、`404` 不存在（跨租户访问同样返回 404 或不可见）、
`409` 冲突、`422` 校验失败、`429` 配额/限流、`500` 服务端错误、`503` 数据库暂不可用
（`code=database_unavailable`，带 `Retry-After: 3`；业务请求在几秒内快速失败，不进入业务）。

## 3. 接口分组

| 分组 | 前缀 / 代表端点 | 说明 |
| --- | --- | --- |
| 健康与元信息 | `GET /health`、`GET /meta` | 版本、形态、数据库状态、初始化状态 |
| 认证与凭据 | `/auth/login`、`/auth/register`、`/auth/bootstrap`、`/auth/me`、`/auth/api-keys` | 注册/初始化/登录、租户 API Key |
| 成员与管理 | `/admin/members`、`/admin/tenant/*`、`/admin/tenants` | 成员、角色、租户生命周期、导出任务 |
| 模型治理 | `/admin/models`、`/admin/model-routes`、`/admin/rate-limits`、`/admin/safety-rules`、`/diagnostics/model/*` | 模型配置、路由、限流、安全规则、熔断诊断 |
| 对话与回合 | `/chat/sessions`、`/chat/messages/*`、`/runtime/turns`、`/workspace/overview` | 会话、消息、回合终态、工作台读数 |
| 知识库与 RAG | `/knowledge/*`、`/knowledge/bases`、`/knowledge/eval/*` | 入库、检索、分块/版本/质量/生命周期、评测集 |
| 数据源 | `/data-sources/*` | 连接器、同步、Webhook、死信、血缘 |
| 流程与编排 | `/workflows/*`、`/agents/plans` | 工作流图、人工任务、多智能体 |
| 可观测 | `/observability/*`、`/traces/*`、`/chat/messages/{id}/feedback` | 指标、告警、日志导出、反馈复核 |
| 成本与计费 | `/billing/*` | 价格目录、计量、分摊、账单、预算 |
| 扩展与审批 | `/skills`、`/approvals`、`/approvals/{id}/decision`、`/audit` | 技能注册、高风险审批、审计 |
| 运营台 | `/ops/*` | 跨租户总览、停用恢复、失败登录 |
| 内部接口 | `/internal/model/stream`、`/internal/runtime/turns/{id}/heartbeat` | 后端 ↔ 运行时，非公开 |
| FDE 实施 | `/fde/*` | 实施台账、运行事件、快照、令牌、证据包（18 个端点） |

会话列表与详情（`GET /chat/sessions`、`GET /chat/sessions/{id}`）都带 `usage` 对象：
`prompt_tokens`、`completion_tokens`、`total_tokens`、`requests`、`cost`、`currency`、
`priced`、`unpriced_models`。费用按任务归集，单价优先取租户登记价，其次取平台参考价；
没有单价的模型不按 0 元伪装，而是 `priced=false` 并在 `unpriced_models` 列出模型名。

## 4. 典型调用

```bash
# 登录
curl -s -X POST http://127.0.0.1:8080/api/auth/login \
  -H 'content-type: application/json' \
  -d '{"email":"admin@example.com","password":"..."}'

# 健康检查（免鉴权）
curl -s http://127.0.0.1:8080/api/health

# 建会话并发一轮消息
curl -s -X POST http://127.0.0.1:8080/api/chat/sessions \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' -d '{}'
curl -s -X POST http://127.0.0.1:8080/api/chat/sessions/$SESSION_ID/messages \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"content":"你好"}'
```

## 5. 约定

- 租户上下文来自凭据，不接受请求体指定 `tenant_id`；跨租户访问一律不可见；
- 列表接口返回数组；需要分页的接口在 OpenAPI 中标注 `limit` / `offset` 或游标参数；
- 异步索引：上传大文档立即返回 `status=indexing`，用 `POST /api/knowledge/documents/{id}/index` 补齐缺失块；
- 幂等：入站 Webhook 支持 `Idempotency-Key`；FDE 运行事件按 `event_id` 幂等；
- 接口文档在 `private` 形态默认关闭，是交付安全基线的一部分，不要随意打开。
