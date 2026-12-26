# 开发与测试

## 1. 环境要求

| 依赖 | 版本 | 必需性 |
| --- | --- | --- |
| Python | 3.12+ | 必需 |
| Node.js | >= 24.9（DSH 要求） | 必需 |
| Bash（Git Bash / WSL / Linux） | — | 跑脚本需要 |
| Docker | 近期版本 | 可选：生产部署、容器沙箱 |
| PostgreSQL + pgvector | 16 + 0.8+ | 可选：生产库形态；开发用 SQLite |
| tesseract + chi_sim、poppler | 5.x | 可选：扫描件 OCR |

## 2. 本地开发

```bash
cp .env.example .env          # 留空即以桩通道启动
bash scripts/dev_up.sh        # 建 venv、装依赖、起 backend + runtime + web + ops-web
```

| 入口 | 地址 |
| --- | --- |
| 租户端 | http://127.0.0.1:5173 |
| 运营台 | http://127.0.0.1:5174 |
| OpenAPI 文档 | http://127.0.0.1:8080/api/docs（private 形态默认关闭） |
| 健康检查 | http://127.0.0.1:8080/api/health |
| 运行时健康 | http://127.0.0.1:8090/healthz（需 `X-Internal-Token`） |

停止：`bash scripts/dev_down.sh`。日志在 `tmp/logs/`。

> Windows 上请确保 `.sh` 文件以 LF 检出（仓库 `.gitattributes` 已钉死）；
> WSL 内 Node 版本可能过旧，前端单测与运行时用例建议用宿主 Node >= 24.9。

## 3. 目录导览

| 路径 | 说明 |
| --- | --- |
| `backend/app/api/routes/` | 路由模块；新接口加在这里并在 `router.py` 汇总 |
| `backend/app/services/` | 业务逻辑；路由只做参数校验与调用 |
| `backend/app/models/` | ORM 模型；新表需要同时写 PG / SQLite 迁移 |
| `backend/app/repositories/` | 仓储层；查询必须带租户过滤 |
| `backend/tests/` | pytest 用例；命名 `test_*.py` |
| `agent-runtime/src/` + `test/` | Node ESM 运行时与 node:test 套件 |
| `web/src/`、`ops-web/src/` | Vue 3 租户端 / 运营台 |
| `design/` | 共享令牌、构件与设计审计脚本 |
| `scripts/` | 部署、备份、演练、CI、黄金用例执行器 |
| `tools/fde/` | 实施 CLI 与测试（仅标准库） |
| `docs/` | 文档（索引见 [README.md](README.md)） |
| `golden/` | 黄金用例集（`golden/cases.json` + 执行器） |

## 4. 测试与门禁

```bash
# 后端全量（Windows 上必须指定 --basetemp，否则 pytest 临时目录可能因权限失败）
.venv/Scripts/python.exe -m pytest backend/tests -q --basetemp=../tmp/pytest-base

# 运行时
cd agent-runtime && node --test test/*.test.mjs

# 租户端与运营台
cd web && npx vitest run && npm run build
cd ops-web && npx vitest run && npm run build

# 实施 CLI
python tools/fde/tests/test_fde_cli.py

# 一条命令跑全部静态与单测门禁（日志写 tmp/ci/）
bash scripts/ci.sh
```

`scripts/ci.sh` 覆盖的门禁：

1. 租户过滤静态检查（`scripts/check_tenant_filters.py`）
2. 后端全量用例
3. 运行时用例
4. 前端类型检查 / 单测 / 构建
5. 运营台类型检查、单测（15 项）与构建
6. FDE 工具单测（21 项，`tools/fde/tests/test_fde_cli.py`）
7. 主题审计、无障碍审计、界面质量审计、动效审计、弹层作用域审计（五道设计审计）
8. 数字漂移门禁（`node scripts/gen_facts.mjs --check`）
9. 国际化棘轮（`node scripts/check_i18n.mjs`）
10. 内嵌 widget 构建

设了 `RUOPU_TEST_DATABASE_URL`（指向已启用 RLS 的 PostgreSQL 测试库、最小权限角色连接）时，
`ci.sh` 末尾追加「PostgreSQL + RLS」后端全量；GitHub Actions 的 `pg-rls` 作业用
`pgvector/pgvector:pg16` 服务容器自动跑这一轮——SQLite 下被跳过的 10 条 RLS / pgvector 用例
只有这里才执行。

GitHub Actions 的 `e2e-ui` 作业跑 4 条 Playwright 关键交互（登录、对话、审批、任务筛选）。
本地等价命令是 `bash scripts/e2e_ui.sh`；CI 无系统 Edge，用 `E2E_CHANNEL=` 切到自带 Chromium。
需要外部依赖的测试（Docker 沙箱、OCR、真实模型、OIDC）不在 CI 内，按需用 `scripts/` 下的专项脚本运行。

本地 OIDC 复测用 `scripts/oidc_verify.py`；Dex 的 issuer 为 `http://127.0.0.1:5556/dex`，
`staticClients` 必须使用 `id: ruopu`、`secret: ruopu-dev-secret`（旧 Lattice 名称不再识别），
否则换取 token 与受众校验会按预期返回 401。测试配置只放本地临时目录，不入库。

### 黄金用例集

```bash
python scripts/golden_suite.py             # 离线核心（core 层）
python scripts/golden_suite.py --tier all  # core + live + model
python scripts/golden_suite.py --list
```

黄金用例集是「发版前最小可信集」：每条指向已有的自动化锚点，`min_passed` 防止误删测试后空跑通过。
说明见 [golden/README.md](../golden/README.md)。

## 5. 数据库迁移

- 启动时默认自动建表/迁移（`MIGRATE_ON_STARTUP=1`）；生产最小权限部署置 0，迁移由 `migrate` 服务执行；
- 新增表/列：先改 ORM 模型，再补 `backend/migrations/postgresql/` 与 `backend/migrations/sqlite/` 对应脚本（文件名递增）；
- 带 `tenant_id` 的新表：迁移后重跑 `scripts/pg_rls_setup.py --apply` 生成 RLS 策略；
- 迁移只加不改；破坏性变更必须先备份，走 `scripts/backup.sh` → 变更 → 验证流程。

## 6. 文档与事实门禁

- 修改接口数 / 表数 / 页面数 / 前端用例后运行 `node scripts/gen_facts.mjs` 更新 `docs/project-facts.md`；
- `check_i18n.mjs` 要求硬编码中文不增加；新增界面文案请走 `t()`（词条在 `web/src/locales/`）；
- README 中「前端 | 租户端 N 个页面 / M 条业务路由 … 个构件 … 个测试文件 / K 项用例」一行会被 `gen_facts --check` 校验；
- 文档命名与索引见 [README.md](README.md)。

## 7. 提交与协作

- 小步提交：一个提交说明一件事及其影响面；
- 提交信息用中文或英文均可，建议首行不超过 72 字符；
- 参与贡献请阅读 [CONTRIBUTING.md](../CONTRIBUTING.md)，提交需带 `Signed-off-by`（DCO）；
- 报告安全问题请走 [SECURITY.md](../SECURITY.md)，不要开公开 issue。

## 8. 常见问题

| 现象 | 处理 |
| --- | --- |
| `npm install` 报 `EBADENGINE`，运行时起不来 | Node < 24.9；升级 Node |
| WSL 里 `bash scripts/*.sh` 报 `syntax error near '${\r'` | 文件被 CRLF 污染；重新检出（`.gitattributes` 已设 LF） |
| pytest 在 Windows 报临时目录权限错 | 加 `--basetemp=../tmp/pytest-base` |
| 私有化实例打开 `/api/docs` 得 404 | 默认关闭；需要时设 `API_DOCS_ENABLED=1` 并重启后端 |
| 前端单测在 WSL 失败 | WSL 的 Node 版本过低；用宿主 Node 或在 Linux CI 上跑 |
| 真实模型报 502 / 401 | 看 `tmp/logs/backend-err.log`；401 是密钥问题，502 是上游不可达 |
| 端口被占用 | 部署引擎自动避让并写 `fde/state/port-map.json`；开发环境清理 `tmp/` 后重启 |
