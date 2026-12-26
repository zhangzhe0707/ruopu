# Ruopu FDE 实施手册

面向「把 Ruopu 装到客户机器上并交付」这件事：谁做、按什么顺序做、每步的出口条件是什么、
出问题怎么定位和回退。工具是 `tools/fde/fde.py`（仅 Python 标准库）+ `scripts/deploy_up.sh`（六阶段部署引擎）。

配套文档：私有化安装细节见 [deployment.md](deployment.md)，
日常运维见 [operations.md](operations.md)。

---

## 1. 六阶段台账与出口条件

实施过程固定六段，顺序不可跳跃。每段推进都要带证据（体检结果 / 部署日志摘要 / 验收用例结果之一），
只改状态会被服务端拒绝（422），跳段会被拒绝（409），退段必须写原因并留痕。

| 阶段 | 要做什么 | 出口条件（离开本段的判据） |
| --- | --- | --- |
| 评估 | 目标机体检、网络与端口摸底、模型端点连通性、交付形态确认 | 体检 JSON 落盘；必检项完成；端口与代理决策已记录 |
| 配置 | 渲染 `.env.deploy`、证书、入口配置，确定端口与代理 | 配置校验通过（`deploy_preflight.sh`）；密钥不回显 |
| 部署 | 六阶段引擎跑通：预检 → 制品 → 数据层 → 应用层 → 入口 → 验证 | 运行 succeeded；journal 六段齐全；部署报告已生成 |
| 验收 | 端到端冒烟（入口、RLS、审批、计量、审计） | 冒烟 0 FAIL；真实模型对话与运营台按形态 SKIP 属正常 |
| 交付 | 交付物清单核对、管理员口令交接、离线包与备份留档 | 交付材料入台账；备份可恢复演练过至少一次 |
| 运维交接 | 值班方式、备份策略、升级路径、故障处置口径 | 运维交接材料入台账；客户方确认 |

### 检查项

检查项分必检与选检，按阶段挂载（后端 `FdeChecklistItem`）。必检项未完成或未豁免时，
工作台「推进阶段」按钮为禁用态，服务端也会拦。豁免必须写原因，等同留痕。

---

## 2. CLI 十个命令

```bash
python3 tools/fde/fde.py --help
```

| 命令 | 作用 | 关键参数 | 典型退出码 |
| --- | --- | --- | --- |
| `init` | 生成实施项目骨架（`fde-project.json`、`env.template`、`evidence/`、`logs/`） | `--dir --code --name --mode --token --api --force` | 0 / 3 |
| `plan` | 解析引擎 `--plan`，输出六段计划（前置、产物、指纹、上次状态） | `--root` | 0 / 4 |
| `preflight` | 主机体检：OS 家族、内核、cgroup、内存/磁盘、Docker 与 compose、docker 组、端口、时钟偏差、模型端点 | `--env` | 0（有 WARN）/ 3（有 FAIL） |
| `render` | 渲染 env 与入口配置；密钥只回显 `***` | `--template --out --env --set K=V` | 0 / 2 / 3 |
| `deploy` | 调部署引擎 | `--mode --from --resume --rollback --skip-build --offline --allow-stub --data-host --proxy` | 0 / 2 / 3 / 4 / 5 |
| `upgrade` | 升级：备份 → 快照 → 迁移 → 应用层重启 → 验证，失败自动回滚 | `--version --skip-build --allow-stub --data-host --proxy` | 0 / 4 |
| `accept` | 端到端验收，复用 `scripts/deploy_smoke.py`；`--eval` 时追加评测门禁 | `--env --eval --eval-set --email --password` | 0 / 5 |
| `eval` | 跑金标准评测集，按门槛与上一版基线判定「答得准不准」 | `--set --baseline --retrieval-only --top-k --limit --min-<metric>` | 0 / 3 / 4 / 5 |
| `guardrails` | 四层护栏逐项核验（提示词 / 工具 / 流程 / 监控） | `--env --email --password` | 0（无 FAIL）/ 3 / 5 |
| `report` | 上报工作台，或生成证据包 | `--run --out --offline --backend-run-id` | 0 / 3 |

退出码：`0` 成功、`2` 参数错误、`3` 前置不满足、`4` 执行失败、`5` 校验失败。
CLI 把引擎退出码原样透传，所以脚本里可以直接按码分支。

所有命令的 stdout 是**单个 JSON 对象**（`ok/command/code/data`），人读进度走 stderr——
工作台和你的监控脚本可以放心解析 stdout。

### 2.1 评测门禁：证明「答得准」，而不只是「起得来」

冒烟能证明服务活着、审批走得通，证明不了知识库答得对。`eval` 补的是这一环：

```bash
# 跑最新评测集，与上一版基线比较；不达标退出 5
python3 tools/fde/fde.py eval --set "客户金标准" --baseline last

# 只算检索与拒答（不调模型），用于桩模式或成本敏感场景
python3 tools/fde/fde.py eval --retrieval-only
```

判定规则有三条，缺一不可：

1. **绝对门槛**：`recall5 ≥ 0.80`、`answer_accuracy ≥ 0.70`、`refusal_accuracy ≥ 0.80`（可用
   `--min-<metric>` 覆盖，metric 取 `recall5` / `citation-precision` / `answer-accuracy` / `refusal-accuracy`）。
2. **基线不退化**：同一指标比上一版低超过 `0.03` 即判失败。只卡绝对阈值会让「本来 0.95 掉到
   0.81」的退化悄悄过关。
3. **误拒率 ≤ 0.10**：开拒答阈值会带来反向风险——正例被判成「没依据」。只盯 `refusal_accuracy`
   会让「全部拒答」看起来满分，所以要把误拒数一起卡住。

三条口径必须知道：

- **引用正确率默认不做门槛**：它等于「命中数 / top_k」，参考文档只有一篇时天花板就是 `1/5=0.2`。
  拿它卡阈值只会惩罚 top_k；需要时用 `--min-citation-precision` 显式开。
- **桩模式下自动退化**：`ALLOW_STUB=1` 或没配模型端点时，评测只算检索与拒答，`answer_accuracy`
  记 SKIP，不参与判定——桩通道跑通不能当交付证据。
- **评测集没有负例题时** `refusal_accuracy` 不可测，同样记 SKIP。

**拒答准确率为 0 是最常见的真实结论**，而且往往不是评测集的问题。这里踩过两个坑，都已修：

1. 平台默认调用（没有显式建策略时）曾把 `refusal_enabled` 兜底成 `false`，与模型列、接口默认
   不一致——私有化首装正是「没有策略行」的场景，等于默认不拒答。现已统一为 `true`。
2. 就算开关打开，`min_score` 也拦不住无关问题：融合分是**按本次查询的最高分归一化**的，
   任何问题的头名都接近 `1.0`（实测「火星殖民地的企业所得税税率是多少」拿到 `1.00`）。
   用它的阈值判拒答，等于没有阈值。

现在的拒答用两个**绝对**信号（不看名次，只看这件事的资料在不在库里）：

| 信号 | 含义 | 策略字段 / 默认 |
| --- | --- | --- |
| 查询词覆盖率 | 问题里的内容词（去掉疑问词、按 idf 加权）有多大比例真的出现在最相关分块里 | `min_coverage` / `0.25` |
| 绝对余弦相似度 | 未归一化的向量相似度，用来兜住「换了说法问同一件事」 | `SEMANTIC_FLOOR` / `0.55`（代码常量） |

判定顺序：没命中 → 拒；命中但最高分低于 `min_score` → 拒；覆盖率低于 `min_coverage` 且绝对相似度
低于语义兜底 → 拒。决策里会回显 `coverage`、`similarity`、`min_coverage`，评测逐题明细里同样带着，
现场可以直接按这些数调阈值，不用猜。

实测对照（同一份语料）：「标准付款账期是多少天」覆盖率命中、正常作答；
「火星殖民地的企业所得税税率是多少」覆盖率 `0.00`、相似度 `0.28`，被拒。
正例题的实测覆盖率是 `0.34` 与 `0.56`，负例是 `0.00`；默认 `min_coverage=0.25`
取在正例下沿之下留余量——阈值贴着正例（例如卡 `0.34`）会因为分块策略微调就误杀。

调阈值的顺序建议：先看 `eval` 逐题明细里正例题的 coverage 分布，把 `min_coverage` 定在正例下沿
再往下留 10%；若正例题被误拒（门禁里的**误拒率**超过 10% 会直接判失败），说明阈值标高了。

`accept --eval`（或在 `fde-project.json` 里设 `gates.eval.enabled=true`）会把门禁并进验收：
冒烟全过、评测不达标时验收仍然失败，`acceptance.json` 里能看到具体是哪一项。

### 2.2 护栏体检：四层逐项核验

```bash
python3 tools/fde/fde.py guardrails     # 结果写到 fde/state/guardrails.json
```

| 层 | 核验项 | 判定 |
| --- | --- | --- |
| 提示词层 | 模型通道是否真实、提示词模板可读 | 桩模式 WARN；模板 0 个 WARN |
| 工具层 | 审批通道可读、安全规则已配置、拒答阈值已启用 | 读不到 FAIL；规则 0 条 WARN；策略显式关掉拒答 FAIL |
| 流程层 | `TURN_TIMEOUT_MS`、`TURN_MAX_OUTPUT_BYTES`、`MAX_STEPS` | 缺失或超上限 FAIL |
| 监控层 | 审计留痕可读、数据库方言 | 审计读不到 FAIL；非 PG WARN |

私有化形态不交付运营台，平台级接口（模板、安全规则）返回 403 时记 SKIP 而不是 FAIL——
这是设计如此，不是缺陷。`FAIL > 0` 时命令退出 5。

### 2.3 需求确认单与变更记录

`init` 会生成两个模板文件，配合台账里的两个非必需检查项：

| 文件 | 内容 | 对应检查项 |
| --- | --- | --- |
| `requirement.md` | 现状、可验证目标、范围与排除项、验收口径、5 Why 记录、客户签认 | `assess / requirement_confirmed` |
| `change-log.md` | 日期、变更内容、影响评估、处置（延期 / 砍范围）、客户确认 | `assess / change_log` |

两项都设为**非必需**：不给客户签单习惯的实施项目不该因此卡住阶段推进；但它们会出现在项目详情里，
交付评审时能被看见。已有项目不会自动补这两项，重建骨架才会带上（不会覆盖已填写的内容）。

---

## 3. 部署引擎：阶段模型与 journal

`scripts/deploy_engine.sh` 是唯一实现，`scripts/deploy_up.sh` 是兼容薄壳（旧参数与默认行为不变）。

| 段 | 前置 | 产物 |
| --- | --- | --- |
| `preflight` 预检 | Docker 可用、compose v2、openssl/curl | `.env.deploy`、`fde/state/host-profile.json`、`fde/state/port-map.json`、`fde.host.json` |
| `artifacts` 制品就绪 | 预检通过；镜像可构建或已就绪 | 5 个应用镜像、离线包校验结果 |
| `data` 数据层 | 制品就绪；PG 可启动 | postgres 容器、迁移版本、RLS 自检结果 |
| `app` 应用层 | 迁移与 RLS 通过 | backend / agent-runtime / web（saas 含 ops-web） |
| `edge` 入口层 | 证书就位、应用层健康 | `deploy/tls`、`deploy/edge-rendered`、edge 容器 |
| `verify` 验证 | 三条入口可达 | 就绪结果、首个管理员、冒烟 PASS/FAIL、部署报告 |

状态目录（目标机项目目录下）：

```
fde/state/
  latest-run                 最近一次运行 id
  last-run.state             每行 `<阶段>|<状态>|<指纹>`，供 --resume 用
  fde.host.json              目标机画像（交付物）
  port-map.json              端口决策（默认值/原值/现值/原因）
  runs/<run_id>/
    journal.jsonl            阶段流水
    events.jsonl             上报事件（event_id 幂等）
    logs/<stage>.log         每段日志（已脱敏）
    report.md / report.json  部署报告
  snapshots/snap-<时间>-<阶段>/
    files/                   配置、证书、渲染产物
    images.txt               镜像 tag 映射
    data/<时间>/             db.dump、data.tar.gz、manifest
    SHA256SUMS
```

`journal.jsonl` 每行字段：

```json
{"ts":"2026-11-27T10:42:57Z","run_id":"20261127T104253-3793","stage":"preflight",
 "stage_title":"预检","status":"succeeded","exit_code":0,"duration_ms":3768,
 "fingerprint":"426beefc…","log_digest":"fb3ca496…","blocker":""}
```

指纹由环境关键键、镜像 ID、compose 与渲染产物的 hash 合成：**输入没变就不该重跑**，
`--plan` 会把「指纹未变，resume 会跳过」直接标出来。

---

## 4. 续跑、回滚与升级

### 续跑 `--resume`

```bash
python3 tools/fde/fde.py deploy --resume
```

- 起点 = 第一个状态不是 `done` 的阶段；阶段开始时会写 `running`，所以**被强杀的那一段不会被当成完成**。
- 起点之前的段按「指纹未变」跳过并在 journal 里写明原因；起点之后的段一律重跑，
  不沿用上一轮的结论（那轮根本没走到它们）。
- 六段都已完成时 `--resume` 直接告知无需续跑，不会空跑一遍。

### 回滚 `--rollback`

```bash
python3 tools/fde/fde.py deploy --rollback snap-20261127T120126-verify
python3 tools/fde/fde.py deploy --rollback latest      # 最近一份快照
```

- 回滚前先校验 `SHA256SUMS`，文件被改过就拒绝（退出码 5），不会拿半个快照去恢复。
- 恢复 `.env.deploy`、证书、入口渲染产物与镜像 tag；数据要不要一起回，用 `--rollback-data` 显式开启
  （危险操作，默认不动库）。
- 回滚完**必须跑验证**：就绪 + 冒烟，过了才算「回到可用状态」，没过会明确报出来。
- 注意选对快照：失败那轮自己也会留下快照，`latest` 可能是「坏的那份」。要回到故障前，
  用那次成功运行里的快照 id。

### 升级 `upgrade`

```bash
python3 tools/fde/fde.py upgrade --version v2-test --skip-build
```

顺序是：预升级备份（`scripts/backup.sh`）→ 快照 → 迁移 → 应用层重启 → 入口 → 验证；
任何一步失败就自动回滚到预升级快照。台账里记 `kind=upgrade` 与版本进出。

**回滚口径**：配置与镜像走快照回滚；数据走升级前的备份（`backups/<时间戳>/`）。
迁移通常不可逆，所以「升级前先备份」不是建议而是前提——`upgrade` 会自己先备一次，
但跨版本大升级建议再手工跑一次 `bash scripts/backup.sh` 并核对。

---

## 5. 目标机适配

### 代理

- `.env.deploy` 里的 `HTTP_PROXY/HTTPS_PROXY/NO_PROXY` 同时作用于**构建期**（BuildKit 预定义代理参数）
  与**运行期**（`deploy/docker-compose.proxy.yml`）。
- 宿主上是 `127.0.0.1` 的代理默认**不注入**容器：容器里的 127.0.0.1 指容器自己，注入了只会连不上。
  需要时用 `--proxy http://172.17.0.1:3128` 指到宿主可达地址。
- 踩过的坑：compose 插值优先级是「shell 环境 > `--env-file`」，宿主导出的代理会盖掉配置。
  引擎调用 compose 时会先把代理变量从子进程环境摘掉，强制以 `.env.deploy` 为准。

### 非 root

- 1024 以下端口一律避开（`pick_port` 会抬到 1024 以上）。
- 校验当前用户是否在 `docker` 组；不在就明确提示，不擅自 `usermod`。
- 目录属主写在画像里（`state_dir_owner`），交付前可核对。

### 端口避让

预检会探 `WEB_PORT/OPS_PORT/TLS_PORT/TLS_OPS_PORT/HTTP_REDIRECT_PORT/MOCK_LLM_PORT`：

- 被**别人**占用 → 选空闲端口，改写 `.env.deploy`，并把决策写进 `port-map.json`；
- 被**本项目自己**的容器占用 → 判定为正常（`keep`），重跑不会把整套端口往后挪。

### 双机形态（应用节点 + 数据节点）

只做「应用节点与数据节点分离」，不做集群编排：

```bash
# 数据节点
POSTGRES_USER=ruopu POSTGRES_PASSWORD=*** POSTGRES_DB=ruopu \
  docker compose -p ruopu-data -f deploy/docker-compose.data-node.yml up -d

# 应用节点
python3 tools/fde/fde.py deploy --data-host 10.0.0.9:5432
```

前置条件：应用节点能访问数据节点的 5432；数据节点的库已初始化；迁移仍在应用节点执行（连远端库）。
**未实测范围**：本仓库只在单机验证过，双机形态做到 compose 渲染与数据层分支的代码覆盖，
上线前请在真实两台机器上按本节的命令跑一遍。

### 国产化 OS

画像按 `/etc/os-release` 识别 `kylin / uniontech(deepin,uos) / openeuler / rhel / debian` 家族，
缺 Docker 时按家族给出安装指引（只打印，不改系统）。**未在真机验证**麒麟/统信/openEuler，
交付前需在目标发行版上跑一次 `preflight` 与完整安装。

---

## 6. 实施令牌与证据包

### 令牌

- 格式 `fde_<prefix>_<secret>`，库里只存 PBKDF2 哈希与盐，明文只在签发时返回一次。
- 限定项目范围，作用域 `runs:write,evidence:write`，可随时吊销（吊销后立即失效）。
- 与登录令牌分离：它进不了运营台，只能上报本项目自己的运行与证据。

### 上报

`deploy` 结束时把 `journal.jsonl` 转成事件，按 `event_id=<run_id>-<stage>-<status>` 每 100 条一批
POST 到 `/api/fde/runs/{id}/events`（服务端按 `event_id` 幂等），再 `/finish` 收尾。

### 断网回填

private 客户机通常连不到工作台，走证据包：

```bash
python3 tools/fde/fde.py report --offline --out tmp/evidence/fde-<时间戳>
```

产物：

```
manifest.json   运行 id、项目、生成时间、每个文件的 sha256 与大小
SHA256SUMS      sha256sum -c 可直接校验
journal.jsonl / events.jsonl / report.md / report.json
logs/*.log      已脱敏（*_PASSWORD / *_KEY / *TOKEN / *SECRET → ***）
fde.host.json / port-map.json
```

回到有网的环境后，用工作台的证据包导入（带 SHA256 校验，校验失败即拒收）。
`deploy` 在联网失败时会自动标 `upload.mode=offline` 并提示走这条路，不会让部署结果丢掉。

---

## 7. 常见故障与判据

| 现象 | 判据/原因 | 处置 |
| --- | --- | --- |
| `--plan` 里某段「上次：failed」 | 上一轮在该段失败 | 看 `runs/<id>/logs/<stage>.log`，修好后 `--resume` |
| 验证段「对话未走真实模型」FAIL | 模型端点不可用（实测遇到过 DeepSeek `402 Payment Required`） | 充值或换端点；仅验证管道可用 `--allow-stub`（对话记 SKIP，**不算交付证据**） |
| `npm ci` 报 ECONNRESET | 构建机到 registry 不稳 | 引擎自动回退 `agent-runtime.offline.Dockerfile`（用仓库内 node_modules），日志会写 `[WARN] 运行时镜像 npm ci 失败，改用…` |
| `Bind for 0.0.0.0:xxxx failed: port is already allocated` | 端口被占（常见于上一套栈没停） | 预检会自动避让；已写死的配置改 `.env.deploy` 后 `--rollback <good-snap>` 或改端口重跑 |
| 入口 502 且 edge 日志报连不上旧 IP | nginx 启动时缓存了 upstream IP，应用层重建后 IP 变了 | 引擎入口层已强制 `--force-recreate edge`；老版本手工 `docker compose up -d --force-recreate edge` |
| `--resume` 提示「没有未完成的阶段」 | 六段都已完成 | 要整链重跑用 `--from preflight`，只重验用 `--from verify` |
| 回滚后仍不可用 | 快照本身是坏状态，或数据需一起回 | 换更早的已知良好快照；数据问题加 `--rollback-data` 或从 `backups/` 恢复 |
| 端口探测卡住很久 | 端口被防火墙 DROP | 引擎探测已加 2 秒超时；仍慢就检查安全组策略 |

### 升级/不升级的判据

- 客户环境与目标版本差异只在应用层（代码、依赖）→ 直接 `upgrade`；
- 涉及 PG 大版本、扩展或卷布局 → 先 `restore.sh` 演练一遍恢复，再升级；
- 客户现场无法停机 → 先在一模一样的机器上用离线包跑一遍同版本安装 + 升级，验证窗口与耗时再上。
