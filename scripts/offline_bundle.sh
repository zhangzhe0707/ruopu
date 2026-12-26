#!/usr/bin/env bash
# 打一个「拷进内网就能装」的离线包：镜像 + 代码 + 安装脚本 + 校验清单。
#
# 为什么不能只给代码：客户内网没有 registry，也常常没有 pypi/npm 镜像。
# 基础镜像（python/node/nginx/pgvector）和应用镜像是装起来的前提，
# 只能靠 docker save 带过去。
#
# 用法（在 WSL/Linux，本机已有一套可运行部署时）：
#   bash scripts/offline_bundle.sh              # 全量（含镜像，约 1.5–2 GB）
#   bash scripts/offline_bundle.sh --skip-images # 只打代码与脚本（结构自检用）
#
# 产物：dist/ruopu-offline-<版本>/
#   images/ruopu-images.tar.gz   所有镜像（一个 tar，共享层只存一份）
#   ruopu-app.tar.gz             代码快照（不含 .env、密钥、证书、数据、node_modules）
#   install.sh                     目标机上的入口
#   README-离线安装.md              给客户运维看的步骤
#   MANIFEST.txt / SHA256SUMS      版本、镜像摘要、校验和
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKIP_IMAGES=0
for arg in "$@"; do
  case "$arg" in
    --skip-images) SKIP_IMAGES=1 ;;
    *) echo "未知参数：$arg"; exit 2 ;;
  esac
done

VERSION="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M)"
OUT="$ROOT/dist/ruopu-offline-${VERSION}"

# 运行期需要的全部镜像。应用镜像由 deploy_up.sh 构建；基础镜像在 compose 里直接被引用
# （postgres/edge/演练用 mock），必须一起带走，否则目标机一 `up` 就去拉 registry。
IMAGES=(
  ruopu-backend:latest
  ruopu-migrate:latest
  ruopu-agent-runtime:latest
  ruopu-web:latest
  ruopu-ops-web:latest
  pgvector/pgvector:pg16
  nginx:1.27-alpine
  python:3.12-slim-bookworm
)

echo "== 1/5 检查镜像 =="
if [ "$SKIP_IMAGES" -eq 0 ]; then
  missing=()
  for image in "${IMAGES[@]}"; do
    if ! docker image inspect "$image" >/dev/null 2>&1; then missing+=("$image"); fi
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "[FAIL] 缺少镜像：${missing[*]}"
    echo "       先跑一次 bash scripts/deploy_up.sh（或 --saas 把运营台也建出来）再打包"
    exit 1
  fi
  echo "[PASS] ${#IMAGES[@]} 个镜像齐全"
else
  echo "（跳过镜像检查）"
fi

echo "== 2/5 准备目录 =="
rm -rf "$OUT"
mkdir -p "$OUT/images"

echo "== 3/5 代码快照 =="
# 打包前归一化行尾：Windows 工作区里的 .sh 可能是 CRLF，进了包会在客户机
# 报 `syntax error near '${\r'`，而现场没有 git 可以修。
if [ -x "$ROOT/scripts/fix_eol.sh" ] || [ -f "$ROOT/scripts/fix_eol.sh" ]; then
  bash "$ROOT/scripts/fix_eol.sh" --quiet || echo "[WARN] 行尾归一化有失败项，包内脚本可能无法在 Linux 执行"
fi
# 刻意排除：密钥（.env/.env.deploy/secrets/tls）、数据（data/backups）、
# 可重生成依赖（node_modules/.venv/vendor/wheels/edge-rendered）、
# 过程产物（tmp/dist/docs/design-previews）。
tar -czf "$OUT/ruopu-app.tar.gz" -C "$ROOT" \
  --exclude='./.git' \
  --exclude='./.venv' \
  --exclude='*/node_modules' \
  --exclude='./tmp' \
  --exclude='./dist' \
  --exclude='./data' \
  --exclude='./backups' \
  --exclude='./vendor' \
  --exclude='./.env' \
  --exclude='./.env.deploy' \
  --exclude='./deploy/secrets' \
  --exclude='./deploy/tls' \
  --exclude='./deploy/edge-rendered' \
  --exclude='./docs/design-previews' \
  .
echo "[PASS] 代码快照 $(du -h "$OUT/ruopu-app.tar.gz" | cut -f1)"

if [ "$SKIP_IMAGES" -eq 0 ]; then
  echo "== 4/5 导出镜像（几个 GB，需要几分钟）=="
  # 一次 save 全部镜像：共享层只写一份，比逐个 save 小得多。
  docker save "${IMAGES[@]}" | gzip -6 > "$OUT/images/ruopu-images.tar.gz"
  echo "[PASS] 镜像包 $(du -h "$OUT/images/ruopu-images.tar.gz" | cut -f1)"
else
  echo "== 4/5 跳过镜像导出 =="
fi

echo "== 5/5 安装脚本与清单 =="
cp "$ROOT/scripts/offline_install.sh" "$OUT/install.sh"
chmod +x "$OUT/install.sh"
cp "$ROOT/docs/deployment.md" "$OUT/README-离线安装.md"

{
  echo "Ruopu 离线安装包"
  echo "generated_at=$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  echo "git_commit=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
  echo "host_docker=$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo unknown)"
  echo "host_compose=$(docker compose version --short 2>/dev/null || echo unknown)"
  echo
  echo "[images]"
  if [ "$SKIP_IMAGES" -eq 0 ]; then
    for image in "${IMAGES[@]}"; do
      digest="$(docker image inspect "$image" --format '{{index .RepoDigests 0}}' 2>/dev/null || true)"
      size="$(docker image inspect "$image" --format '{{.Size}}' 2>/dev/null || echo 0)"
      printf '%s id=%s size=%sMB %s\n' "$image" \
        "$(docker image inspect "$image" --format '{{.Id}}' | cut -c8-19)" \
        "$((size / 1024 / 1024))" "${digest}"
    done
  else
    echo "(未包含镜像)"
  fi
  echo
  echo "[payload]"
  echo "app=ruopu-app.tar.gz"
  echo "install=install.sh"
  echo "readme=README-离线安装.md"
} > "$OUT/MANIFEST.txt"

(cd "$OUT" && {
  sha256sum ruopu-app.tar.gz
  [ -f images/ruopu-images.tar.gz ] && sha256sum images/ruopu-images.tar.gz
  sha256sum install.sh MANIFEST.txt README-离线安装.md
} > SHA256SUMS)

echo
echo "离线包就绪：$OUT"
du -sh "$OUT"
echo "拷贝整个目录到内网机器，执行：bash install.sh"
