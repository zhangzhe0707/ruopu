# Ruopu 私有化部署与离线安装

面向「交付给一个客户、装在他自己的机器上」这种形态。命令都在目标机（Linux/WSL）上执行，
两个入口：联网机器直接装；内网机器先用离线包。

---

## 1. 私有化形态是什么

`SALES_MODE=private` 不是「把 SaaS 缩水」，而是换了一套组件集合与账号来源：

| 维度 | `private`（本文档） | `saas` |
| --- | --- | --- |
| 运营台（ops-web / 8444） | **不部署、不监听** | 部署，含平台运营员 |
| 账号来源 | 安装时创建首个管理员，其余由管理员添加 | 自助开通租户 |
| 自助注册接口 | 关闭（`POST /auth/register` 返回 403） | 开放 |
| 数据隔离 | 单租户；用户间/部门/密级与文档 ACL 仍生效 | 租户间强制过滤 + RLS |
| RLS | 仍启用（纵深防御） | 启用 |

一个客户买私有化，通常是一个部门 5–20 人共用一套部署。真正起作用的是
**用户间隔离、部门属性、文档 ACL、密级过滤**；租户间隔离在这套形态下只剩「一个租户」，
但代码与策略都保留，将来扩展到多租户不必返工。

---

## 2. 联网机器：一条命令装起来

```bash
cd ruopu

# 内网模型端点先写进 .env（安装时继承，不回显）
#   LLM_BASE_URL=https://llm.corp.local/v1
#   LLM_API_KEY=...
#   LLM_MODEL=qwen2.5-32b-instruct

bash scripts/deploy_up.sh                                 # 默认 private
SERVER_NAME=agent.corp.local bash scripts/deploy_up.sh    # 指定域名
bash scripts/deploy_up.sh --allow-stub                    # 暂无模型，先装起来
```

脚本依次做：生成随机密钥与自签证书 → 渲染入口（私有化不渲染 8444）→ 构建镜像 →
启动 → 等就绪 → RLS 自检 → **创建首个管理员** → 容器端到端验收。

装完会打印：

```text
部署完成（形态：private）：
  租户端  http://127.0.0.1:3000/    （HTTPS https://127.0.0.1:8443/）
  管理员  admin@agent.corp.local  口令 deploy/secrets/owner_password.txt
```

管理员邮箱由 `SERVER_NAME` 派生；无点域名（如 `localhost`）会自动补 `.local`，
因为平台邮箱校验要求含点——不做这一步，登录页会直接 422。

---

## 3. 内网机器：离线包

### 3.1 在联网机器上打包

打包机需要**已经有一套可运行的部署**（镜像存在才能导出）：

```bash
bash scripts/deploy_up.sh --saas        # 或 --private；--saas 会把运营台镜像也建出来
bash scripts/offline_bundle.sh          # 产物在 dist/ruopu-offline-<commit>/
```

产物结构：

| 文件 | 作用 |
| --- | --- |
| `images/ruopu-images.tar.gz` | 8 个镜像（应用 5 个 + pgvector/nginx/python 基础） |
| `ruopu-app.tar.gz` | 代码快照，**不含** `.env`、密钥、证书、数据、`node_modules` |
| `install.sh` | 目标机入口 |
| `MANIFEST.txt` | 版本、git commit、每个镜像的 id/大小/digest |
| `SHA256SUMS` | 校验和（安装时自动核对） |

只打代码不打镜像（几秒钟，用于结构自检）：`bash scripts/offline_bundle.sh --skip-images`

### 3.2 拷到内网并安装

```bash
# 整个目录拷进去（U 盘/内网跳板机），先在包里核对
sha256sum -c SHA256SUMS
tar -tzf ruopu-app.tar.gz | head
# 安装
bash install.sh                              # 默认 private
SERVER_NAME=agent.corp.local bash install.sh
bash install.sh --allow-stub                 # 暂无模型
```

`install.sh` 只做三件事：校验包 → `docker load` → 解包后调用同一个 `deploy_up.sh --skip-build`。
**离线与在线的部署流程是同一条**，差别只在镜像从哪来。

### 3.3 目标机要求

| 项 | 要求 | 检查 |
| --- | --- | --- |
| Docker Engine | 24+ | `docker version` |
| docker compose | v2 插件 | `docker compose version` |
| openssl | 任意近期版本 | `openssl version` |
| 磁盘 | ≥ 15 GB（镜像约 3.5 GB + 数据） | `df -h` |
| 内存 | ≥ 8 GB（PostgreSQL + 后端 + 运行时 + 前端） | `free -g` |
| python3 | **可选**：没有也能装（验收脚本自动改在容器里跑） | `python3 -V` |

---

## 4. 首次登录与改密

1. 浏览器打开 `https://<SERVER_NAME>:8443/`（自签证书需点「继续访问」）。
2. 若系统尚未初始化，登录页会显示「初始化部署」表单；安装脚本已自动做过一次，
   正常情况直接是登录页。
3. 用 `deploy/secrets/owner_password.txt` 里的口令登录。
4. 进入「团队设置」修改口令，并按需添加成员。

管理员口令只写在 `deploy/secrets/owner_password.txt`（权限 600），
日志、接口响应、交付文档里都不会出现。

---

## 5. 接内网模型

平台只用到 OpenAI 兼容契约的两个端点：`POST /chat/completions`、`POST /embeddings`。
常见内网服务都能直接接：

> **公网 DeepSeek 是个例外**：它只有 `/chat/completions`，没有 `/embeddings`。
> 用官方 API 时必须在 `.env.deploy` 里额外指定嵌入来源，否则语义检索会退化成关键词匹配：
>
> ```bash
> LLM_BASE_URL=https://api.deepseek.com/v1
> LLM_MODEL=deepseek-flash
> LLM_EMBEDDING_MODEL=text-embedding-v4
> EMBEDDING_BASE_URL=https://api.example.com/v1      # 或内网嵌入服务
> EMBEDDING_API_KEY=…
> ```
>
> 嵌入维度必须与建表时一致（默认 1024）。换嵌入模型且维度不同时，需要重建
> `chunk_vectors` 并重新入库，否则写入会被维度校验拒绝。

| 服务 | `LLM_BASE_URL` | 备注 |
| --- | --- | --- |
| vLLM | `http://llm:8000/v1` | `--served-model-name` 要与 `LLM_MODEL` 一致 |
| Ollama | `http://llm:11434/v1` | `LLM_MODEL` 用 `qwen2.5:32b` 这类名字 |
| one-api / new-api | `http://gateway:3000/v1` | 做多模型统一入口时最省事 |
| 其他 | 任何 OpenAI 兼容网关 | 需要自定义鉴权头的，前面加一层代理 |

改完 `.env`（或直接改 `.env.deploy` 的 `LLM_*`）后重启后端：

```bash
docker compose --env-file .env.deploy -f deploy/docker-compose.yml up -d backend
curl -s http://127.0.0.1:3000/api/meta
```

界面「连接诊断」页可以点探活，返回 `mode: live` 才算接上；返回 `stub` 说明
三项没配齐或后端没重启。

### 两个必须知道的限制

**1. CPU 推理会撞超时。** 没有 GPU 时 30B 级模型一个回答可能几十秒。平台默认回合上限
`TURN_TIMEOUT_MS=90000`（90 秒）、HTTP 超时 120 秒。实测经常接近这个数就调大
`TURN_TIMEOUT_MS`（例如 180000），并同步调大 `web` 与 `edge` 的 `proxy_read_timeout`。

**2. 小模型的答案质量要单独验。** 检索是真实的，但「7B 模型能不能答对检索到的内容」
是模型能力问题，配置解决不了。建议用客户真实文档 + 30–50 个真实问题先跑一轮
（评测页支持导入题库，见 [fde.md](fde.md) 的评测门禁一节），再决定用多大模型。

---

## 6. 日常运维

```bash
# 状态
docker compose --env-file .env.deploy -f deploy/docker-compose.yml ps
curl -s http://127.0.0.1:3000/api/health
# 备份（数据库 + 数据卷 + 校验清单，输出 backups/<UTC 时间戳>/）
bash scripts/backup.sh
# 从备份恢复到独立环境并核对（不动生产库）
bash scripts/restore.sh backups/<时间戳>
# 停止 / 停止并删数据
bash scripts/deploy_down.sh
bash scripts/deploy_down.sh --purge
```

恢复演练本机实测：**逐表行数一致、原文逐字节一致、恢复后应用可用 4/4，RTO 17–19 秒**。
升级失败时的兜底口径就是「从最近的备份恢复」，所以上线前至少要跑一次 `restore.sh`，
并把 `backups/` 纳入日常备份。

### 升级

离线升级 = 新版本离线包 + 同一路径安装：

```bash
bash install.sh          # 复用已有 .env.deploy；migrate 容器会自动跑新迁移
```

数据卷保留，`.env.deploy` 与证书不被覆盖。**升级前先 `bash scripts/backup.sh`**：
数据库迁移通常不可逆，回退只能靠备份。

`scripts/deploy_up.sh` 现在由六阶段引擎实现，升级也可以走显式的升级路径：

```bash
bash scripts/deploy_up.sh --upgrade --version v2   # 备份 → 快照 → 迁移 → 应用层 → 入口 → 验证
```

升级前会自动跑一次 `backup.sh` 并生成快照；任一步失败按快照自动回滚（配置、证书、渲染产物、
镜像 tag），数据回退仍以备份为准。失败现场留在 `fde/state/runs/<run_id>/`，续跑用 `--resume`、
手动回滚用 `--rollback <snapshot>`；细则见 [fde.md](fde.md)。

---

## 7. 已知边界（不要当成已支持）

- **多副本 / 跨机器**：只验证过同机两进程共享 PostgreSQL 会话；网络分区、时钟偏差、跨机器故障切换未验证。单实例建议 5–20 人使用。
- **浏览器 SSO（授权码流程 / PKCE）**：真实 OIDC 校验（discovery + JWKS）已验证，但浏览器跳转的授权码流程未做；当前支持「IdP 签发 ID Token → 平台验签换会话」。
- **扫描件 OCR**：走 tesseract，需系统装 tesseract 与中文语言包，默认关闭，当前部署镜像未内置；需要时按 `SELF-TEST.md` 相关章节配置。
- **监控告警**：未接入任何监控系统；[operations.md](operations.md) 给了阈值建议，需人工看日志或自行接入。
- **许可证机制**：代码没有任何授权校验。卖服务/实施无需；若按 License 售卖，需另行实现离线校验。
