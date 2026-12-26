#!/usr/bin/env bash
# 用仓库里现成的 node_modules 构建运行时镜像（弱网/离线环境的构建路径）。
#
# 为什么不在 Dockerfile 里 COPY node_modules：主构建上下文有 .dockerignore，
# 全局排除 node_modules（否则每次构建要发送 1.4 GB）。这里用 tar 管道单独喂
# 一个只含必要文件的上下文，主构建路径不受影响。
#
# 用法（在 WSL 里跑）：bash scripts/build_runtime_offline.sh
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${RUNTIME_IMAGE:-ruopu-agent-runtime:latest}"
cd "$ROOT"

[ -d agent-runtime/node_modules ] || { echo "[FAIL] 缺少 agent-runtime/node_modules"; exit 1; }

echo "== 校验依赖完整性 =="
node -e "
const fs=require('node:fs');
const p=require('./agent-runtime/package.json');
// 用目录存在性判断，而不是 require.resolve：DSH 是纯 ESM 包，
// require.resolve 在 CJS 下解析不了它的 exports，会误报缺失。
const miss=Object.keys(p.dependencies).filter(n=>!fs.existsSync('./agent-runtime/node_modules/'+n));
if (miss.length) { console.log('缺少依赖:', miss.join(', ')); process.exit(1) }
console.log('依赖齐全：'+Object.keys(p.dependencies).length+' 个');
"

echo "== 构建镜像 $IMAGE =="
docker build \
  -f deploy/docker/agent-runtime.offline.Dockerfile \
  --build-context deps=agent-runtime \
  -t "$IMAGE" .

echo "[PASS] 已构建 $IMAGE"
docker images "$IMAGE" --format '{{.Repository}}:{{.Tag}} {{.Size}}'
