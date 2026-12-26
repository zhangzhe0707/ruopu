# FDE 实施 CLI

仅依赖 Python 标准库，可单独拷到客户目标机执行。所有命令输出单个 JSON 对象，
人读进度走 stderr；退出码固定 `0/2/3/4/5`。

```bash
python3 tools/fde/fde.py --help
python3 tools/fde/fde.py init --dir ./proj-acme --code ACME-01 --name "Acme" --mode private
python3 tools/fde/fde.py plan   --root /path/to/ruopu
python3 tools/fde/fde.py preflight --root /path/to/ruopu
python3 tools/fde/fde.py render --template proj-acme/env.template --out .env.deploy
python3 tools/fde/fde.py deploy --root /path/to/ruopu --allow-stub
python3 tools/fde/fde.py accept --root /path/to/ruopu
python3 tools/fde/fde.py eval   --root /path/to/ruopu --set "客户金标准"
python3 tools/fde/fde.py guardrails --root /path/to/ruopu
python3 tools/fde/fde.py report --root /path/to/ruopu --offline
```

## 命令与退出码

| 命令 | 作用 | 典型退出码 |
| --- | --- | --- |
| `init` | 生成实施项目骨架（`fde-project.json`、`env.template`、`evidence/`） | 0 / 3 |
| `plan` | 解析引擎 `--plan`，输出六阶段表 | 0 / 4 |
| `preflight` | 主机、资源、端口、时钟、Docker、模型端点体检 | 0（有 WARN）/ 3（有 FAIL） |
| `render` | 渲染 env 与入口配置，密钥只回显 `***` | 0 / 2 / 3 |
| `deploy` | 调部署引擎，支持 `--from/--resume/--rollback/--data-host/--proxy` | 0 / 4 |
| `upgrade` | 备份 → 快照 → 迁移 → 重启 → 验证，失败自动回滚 | 0 / 4 |
| `accept` | 复用 `deploy_smoke.py` 跑端到端验收；`--eval` 追加评测门禁 | 0 / 5 |
| `eval` | 跑金标准评测集，按绝对门槛 + 上一版基线判定；不达标退出 5 | 0 / 3 / 4 / 5 |
| `guardrails` | 四层护栏逐项核验（提示词 / 工具 / 流程 / 监控），结果写 `fde/state/guardrails.json` | 0 / 3 / 5 |
| `report` | 上报工作台，或生成带 `SHA256SUMS` + `manifest.json` 的证据包 | 0 / 3 |

退出码：`0` 成功、`2` 参数错误、`3` 前置不满足、`4` 执行失败、`5` 校验失败。

## 令牌与断网

- 令牌优先级：`--token` > `FDE_TOKEN` > 项目目录下 `.fde-token`（`init --token` 写入，0600）。
- `deploy` 后若连不上工作台，会把上报标成 `offline` 并提示生成证据包；
- `report --offline` 只出包：`manifest.json` 记录每个文件的 SHA256，`SHA256SUMS` 可离线校验。
- 证据包里的日志在落盘前已脱敏（`*_PASSWORD/*_KEY/*TOKEN/*SECRET` 一律 `***`）。

## 评测门禁

`eval` 用 `.env.deploy` 里的 `PRIVATE_OWNER_EMAIL/PASSWORD` 登录（也可 `--email/--password`），
调 `/knowledge/eval/{set}/benchmark` 跑最新集合，然后按两条规则判定：

1. 绝对门槛：`recall5 ≥ 0.80`、`answer_accuracy ≥ 0.70`、`refusal_accuracy ≥ 0.80`；
2. 基线不退化：同一指标比上一版低超过 `0.03` 即失败（`--baseline none` 可关闭）。

桩模式（`ALLOW_STUB=1` 或无模型端点）自动退化为纯检索口径，`answer_accuracy` 记 SKIP。
引用正确率默认不设门槛（会被 top_k 稀释），需要时用 `--min-citation-precision`。
结果写到 `tmp/evidence/eval-<时间戳>/eval.json`。

## 自测

```bash
python3 tools/fde/tests/test_fde_cli.py
```
