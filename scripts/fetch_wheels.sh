#!/usr/bin/env bash
# 生成离线 wheelhouse：把后端全部依赖（含二进制 wheel）下载到 vendor/wheels。
#
# 为什么要它：BuildKit 构建容器在本项目环境下拉大 wheel 会反复读超时，
# 而普通容器下载正常。把下载这一步挪出构建，构建就变成纯本地安装，可反复重放。
#
# 用法（在 WSL 里跑，Docker 可用即可）：
#   bash scripts/fetch_wheels.sh
#   PIP_INDEX=https://pypi.org/simple/ bash scripts/fetch_wheels.sh
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INDEX="${PIP_INDEX:-https://mirrors.aliyun.com/pypi/simple/}"
mkdir -p "$ROOT/vendor/wheels"

echo "== 下载依赖到 vendor/wheels（索引：$INDEX）=="
docker run --rm \
  -v "$ROOT/vendor/wheels:/w" \
  -v "$ROOT/backend:/b:ro" \
  python:3.12-slim-bookworm \
  pip download -q -d /w -i "$INDEX" -r /b/requirements.txt -r /b/requirements-prod.txt

count="$(ls -1 "$ROOT/vendor/wheels" | wc -l)"
size="$(du -sh "$ROOT/vendor/wheels" | cut -f1)"
echo "[PASS] wheelhouse 就绪：${count} 个文件 / ${size}"
