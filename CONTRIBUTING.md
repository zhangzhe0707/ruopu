# 参与贡献

感谢你愿意改进 Ruopu。提交前请先读完本文，以下约定能让评审更快、也让 CI 一次通过。

**GitHub 是主站**（Issue、Pull Request、安全报告都在这里）；[Gitee](https://gitee.com/zhagnzhe0707/Ruopu-ai) 仅作为代码镜像，不接收 issue / PR。

## 1. 开发环境

- Python 3.12+
- Node.js >= 24.9（DSH 要求）
- Bash（Git Bash / WSL / Linux）
- Docker：可选，仅容器沙箱与部署收尾验证需要
- PostgreSQL 16 + pgvector：可选，生产库形态

快速起本地环境：

```bash
cp .env.example .env
bash scripts/dev_up.sh
```

## 2. 提交前的门禁

```bash
bash scripts/ci.sh
```

它会依次跑：租户过滤静态检查、后端全量用例、运行时用例、前端类型检查/单测/构建、
运营台构建、五道设计审计、数字漂移门禁、国际化棘轮与内嵌 widget 构建。全部通过再提 PR。

如果改动涉及接口数、表数、页面数或前端用例数，请运行 `node scripts/gen_facts.mjs` 更新
`docs/project-facts.md`，否则 `数字漂移门禁` 会失败。

新增界面文案请走 `t()`，不要直接写中文到模板/脚本中（`国际化棘轮` 会拦住）。

## 3. 代码约定

- **路由只做校验与调用**：业务逻辑放在 `backend/app/services/`；
- **查询必须带租户过滤**：走仓储层 `tenant_scope`，`scripts/check_tenant_filters.py` 会检查；
- **错误统一**：抛出 `backend/app/core/errors.py` 里的异常类型，不手写任意 JSON 错误；
- **迁移只加不改**：新增表/列同时补 `backend/migrations/postgresql/` 与 `backend/migrations/sqlite/`；
- **缺少外部依赖时显式降级并说明原因**：不要静默成功或伪造结果；
- **提交信息**：首行不超过 72 字符，说明「改了什么、为什么」；一次提交只做一件事。

## 4. CLA（贡献者许可协议）

本项目采用 **Apache-2.0 开源核心 + 商业版单独授权**的双许可模式。为了让同一份代码可以按两条轨道分发，外部贡献需要同意 [CLA.md](CLA.md)：

- 在 Pull Request 中评论：`I have read and agree to the CLA.`；
- 如果你代表公司贡献，请在 PR 中注明公司名称，维护者会联系你签署公司版 CLA；
- 未确认 CLA 的 PR 暂不合并。

建议保留 `git commit -s` 的 `Signed-off-by:`（表示原创与可提交），但双许可所需的再许可授权以 [CLA.md](CLA.md) 为准。

## 5. Pull Request 流程

1. 在 GitHub 上从 `master` 切出分支（`feat/…`、`fix/…`、`docs/…`），并确保 PR 的 base 是 GitHub 主站；
2. 写清背景、改动点、验证方式（贴 `scripts/ci.sh` 结果或相关日志）；
3. 涉及 UI 变更请附截图或说明设计审计结果；
4. 涉及接口/配置变更请同步更新 `docs/`；
5. 确认同意 [CLA.md](CLA.md)；
6. 至少一位维护者评审通过后合并。

## 6. 安全问题

不要在公开 issue 中披露漏洞。请按 [SECURITY.md](SECURITY.md) 使用 GitHub 私密漏洞报告通道。

## 7. 行为准则

参与本项目即表示同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
