#!/usr/bin/env bash
# 构建沙箱镜像（幂等）。
#
# 为什么先复制到 /tmp 再构建：本仓库路径可能含中文，部分 Docker/BuildKit 组合
# 在非 UTF-8 locale 下处理发送上下文时会失败。复制到纯 ASCII 的临时目录最稳。
#
# 用法：
#   bash scripts/sandbox_up.sh                      # 默认 ruopu-sandbox:0.1.0
#   SANDBOX_IMAGE=ruopu-sandbox:dev bash scripts/sandbox_up.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="${HERE}/../deploy/sandbox"
IMAGE="${SANDBOX_IMAGE:-ruopu-sandbox:0.1.0}"
STAGE="${TMPDIR:-/tmp}/ruopu-sandbox-build"

command -v docker >/dev/null 2>&1 || {
  echo "docker CLI 不可用：请在有 Docker 的环境执行（WSL 内直接跑本脚本）" >&2
  exit 1
}

rm -rf "${STAGE}"
mkdir -p "${STAGE}"
cp "${SRC}/Dockerfile" "${SRC}/runner.py" "${STAGE}/"

docker build -t "${IMAGE}" "${STAGE}"
docker image inspect "${IMAGE}" --format 'built {{.Id}} size={{.Size}}'
