#!/usr/bin/env bash
# 离线安装：载入镜像 → 解出代码 → 走与在线部署完全相同的流程（只跳过构建）。
#
# 为什么复用 deploy_up.sh 而不是另写一套：离线与在线唯一合理的差别是
# 「镜像从哪来」。密钥生成、证书、入口渲染、就绪等待、RLS 自检、端到端验收
# 必须完全一致，否则「离线装成功」与「在线装成功」是两种不同的东西。
#
# 用法（在目标机的包目录里）：
#   bash install.sh                        # 默认 private
#   bash install.sh --saas                 # 多租户 SaaS（含运营台）
#   SERVER_NAME=agent.corp.local bash install.sh
#   bash install.sh --allow-stub           # 暂不接模型，先装起来
set -Eeuo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$HERE/app"

fail() { echo "[FAIL] $*"; exit 1; }

echo "== 0/3 前置检查 =="
command -v docker >/dev/null 2>&1 || fail "未找到 docker，请先安装 Docker Engine"
docker info >/dev/null 2>&1 || fail "Docker 守护进程不可用（docker info 失败）"
docker compose version >/dev/null 2>&1 || fail "缺少 docker compose v2 插件"
command -v openssl >/dev/null 2>&1 || fail "缺少 openssl（用于生成部署密钥与自签证书）"
echo "[PASS] docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)，compose $(docker compose version --short 2>/dev/null)"

echo "== 1/3 校验包完整性 =="
if [ -f "$HERE/SHA256SUMS" ]; then
  (cd "$HERE" && sha256sum -c SHA256SUMS --quiet) || fail "校验和不匹配：包可能在传输中损坏，请重新拷贝"
  echo "[PASS] SHA256SUMS 全部匹配"
else
  echo "[WARN] 没有 SHA256SUMS，跳过校验"
fi

echo "== 2/3 载入镜像 =="
if [ -f "$HERE/images/ruopu-images.tar.gz" ]; then
  gunzip -c "$HERE/images/ruopu-images.tar.gz" | docker load
  echo "[PASS] 镜像已载入"
else
  echo "[FAIL] 缺少 images/ruopu-images.tar.gz；若目标机可连 registry，改用在线部署 deploy_up.sh"
  exit 1
fi

echo "== 3/3 解包并安装 =="
rm -rf "$APP"
mkdir -p "$APP"
tar -xzf "$HERE/ruopu-app.tar.gz" -C "$APP"

if [ ! -f "$APP/.env" ] && [ -z "${LLM_BASE_URL:-}" ]; then
  echo "[WARN] 尚未配置模型端点。内网模型请先写入 $APP/.env（LLM_BASE_URL / LLM_API_KEY / LLM_MODEL），"
  echo "       或本次加 --allow-stub 先装起来（对话走桩通道，不能作为交付验收）。"
fi

# 离线模式：镜像已载入，--skip-build 只做「生成密钥 → 渲染入口 → 启动 → 自检 → 验收」
exec bash "$APP/scripts/deploy_up.sh" --skip-build --offline "$@"
