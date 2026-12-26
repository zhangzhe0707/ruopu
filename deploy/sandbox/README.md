# 容器沙箱（已在本机 Docker 上实测）

## 现状

沙箱在真实 Docker 上跑通了：镜像 `ruopu-sandbox:0.1.0`，平台侧 `sandbox.run`
工具与 `/api/developer/sandbox` 接口共用同一个执行器（`backend/app/services/sandbox.py`）。
隔离强度、资源限额、超时回收与日志脱敏都有实测证据，见
`ruopu/tmp/evidence/sandbox-verify.md`。

## 组件

| 文件 | 作用 |
| --- | --- |
| `Dockerfile` | python:3.12-slim-bookworm，装 nodejs，创建 uid 10001 的非登录用户 |
| `runner.py` | 从 stdin 读 `{language, code}`，写临时文件后以子进程执行，限时、截断、区分超时 |
| `docker-compose.sandbox.yml` | 一次性容器的等价定义（平台实际用 `docker run` 逐次启动） |
| `scripts/sandbox_up.sh` | 构建镜像（复制到 ASCII 临时目录再 build） |
| `scripts/sandbox_verify.py` | 对真 Docker 跑隔离与限额核验 |

## 运行参数（平台自动加上，不需要手工敲）

```text
docker run --rm --name ruopu-sbx-<rand> \
  --network none --read-only --tmpfs /tmp:rw,size=16m,mode=1777 \
  --memory 256m --memory-swap 256m --cpus 0.5 --pids-limit 64 \
  --cap-drop ALL --security-opt no-new-privileges \
  -e SANDBOX_TIMEOUT_SECONDS=10 -e SANDBOX_MAX_OUTPUT=20000 -i \
  ruopu-sandbox:0.1.0
```

## 启用步骤

```bash
# 1. 构建镜像（在有 Docker 的环境）
bash scripts/sandbox_up.sh

# 2. 配置：Docker 在 WSL 里时指定发行版
#    SANDBOX_EXECUTOR=auto
#    SANDBOX_DOCKER_DISTRO=UbuntuZ

# 3. 核验
SANDBOX_DOCKER_DISTRO=UbuntuZ .venv/Scripts/python.exe scripts/sandbox_verify.py
```

## 与平台的关系

- `sandbox.run` 工具风险等级为 `high`，必须经审批才会执行；
- 引擎不可用时接口返回 `executed=false` 并给出具体原因（停用 / 找不到 CLI / 镜像缺失），
  不会伪装执行成功，也不会把不可信代码放进服务进程里跑；
- 每次调用一个一次性容器，执行完即销毁，上次写入的文件不会留到下一次；
- 平台不挂载任何业务卷，因此沙箱读不到租户数据与生产库。

## 未覆盖

- GPU、依赖预装分层、并发池（当前每次调用一个一次性容器，冷启动约 0.5–1 秒）；
- 容器逃逸类攻击的对抗性测试（只验证了常规隔离面：网络、文件系统、权限、限额）；
- 长时间运行的交互式调试（当前是「提交一段代码、拿一次结果」）。
