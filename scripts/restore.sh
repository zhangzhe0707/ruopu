#!/usr/bin/env bash
# 从备份恢复到一个**独立**的 compose 项目，先在隔离环境里核对，再决定是否切换。
#
# 为什么不在原地恢复：直接覆盖生产库会让「恢复失败」变成「生产也没了」。
# 这里默认起 ruopu-restore 项目（独立卷、独立端口），核对通过后由人决定切换。
#
# 用法：
#   bash scripts/restore.sh <备份目录>
#   PURGE_AFTER=1 bash scripts/restore.sh backups/20261125T...   # 核对完自动清理演练环境
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${1:?用法: restore.sh <备份目录>}"
[ -f "$SRC/db.dump" ] && [ -f "$SRC/data.tar.gz" ] || { echo "[FAIL] 备份不完整：$SRC"; exit 1; }

ENV_FILE="$ROOT/.env.deploy"
env_get() { sed -n "s/^$1=//p" "$ENV_FILE" | head -1 | tr -d '\r'; }

# 演练用独立项目名与端口，避免碰生产容器
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-ruopu-restore}"
export WEB_PORT="${RESTORE_WEB_PORT:-3100}"
export OPS_PORT="${RESTORE_OPS_PORT:-3101}"
export TLS_PORT="${RESTORE_TLS_PORT:-8543}"
export TLS_OPS_PORT="${RESTORE_TLS_OPS_PORT:-8544}"
export HTTP_REDIRECT_PORT="${RESTORE_HTTP_PORT:-8188}"
COMPOSE=(docker compose --env-file "$ENV_FILE" -p "$COMPOSE_PROJECT_NAME" -f "$ROOT/deploy/docker-compose.yml")

pg_user="$(env_get POSTGRES_USER)"
pg_db="$(env_get POSTGRES_DB)"

cleanup() {
  if [ "${PURGE_AFTER:-0}" = "1" ]; then
    "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
    echo "[INFO] 已清理演练环境（$COMPOSE_PROJECT_NAME）"
  fi
}
trap cleanup EXIT

echo "== 1/5 启动最小依赖（postgres）=="
"${COMPOSE[@]}" up -d postgres
for i in $(seq 1 60); do
  if "${COMPOSE[@]}" exec -T postgres pg_isready -U "$pg_user" -d "$pg_db" >/dev/null 2>&1; then break; fi
  sleep 2
done
echo "[PASS] postgres 就绪"

echo "== 2/5 清空目标库并恢复 =="
# 备份里带着 `GRANT ... TO ruopu_app`（应用角色的权限），而演练环境是全新集群，
# 角色还不存在 —— 不先建角色，pg_restore 会在第一条 GRANT 上就 --exit-on-error 退出。
# 角色是集群级对象，口令与生产一致（演练环境里也只在本机）。
app_role="$(env_get RUOPU_APP_ROLE)"; app_role="${app_role:-ruopu_app}"
app_pw="$(env_get RUOPU_APP_PASSWORD)"
# psql 不在 $$ 美元引用里做变量替换，所以用 format() + \gexec：
# 条件成立才执行创建语句，天然幂等。
"${COMPOSE[@]}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -q -v ON_ERROR_STOP=1 \
  -v role="$app_role" -v pw="$app_pw" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS', :'role', :'pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role')
\gexec
SQL
"${COMPOSE[@]}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -q -c \
  "drop schema public cascade; create schema public;" 
"${COMPOSE[@]}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -q -c \
  "create extension if not exists vector; create extension if not exists pgcrypto;"
"${COMPOSE[@]}" exec -T postgres pg_restore -U "$pg_user" -d "$pg_db" --no-owner --exit-on-error \
  < "$SRC/db.dump"
echo "[PASS] db.dump 已恢复"

echo "== 3/5 恢复数据卷 =="
volume="${COMPOSE_PROJECT_NAME}_ruopu-data"
docker volume create "$volume" >/dev/null
docker run --rm -v "$volume":/dst -v "$(cd "$SRC" && pwd)":/in:ro alpine:3.20 \
  sh -c "rm -rf /dst/* && tar -xzf /in/data.tar.gz -C /dst"
echo "[PASS] data.tar.gz 已解开到 $volume"

echo "== 4/5 建角色与 RLS（与首次部署同一套）=="
# 演练环境不需要重新构建镜像：把已构建好的同名镜像打上演练项目的标签即可。
# 否则演练会去 pip/npm 重新装一遍依赖，慢且依赖构建网络——而演练要验证的是
# "备份能不能恢复"，不是"镜像能不能构建"。
for svc in backend migrate; do
  src="ruopu-${svc}:latest"
  dst="${COMPOSE_PROJECT_NAME}-${svc}:latest"
  if docker image inspect "$src" >/dev/null 2>&1 && ! docker image inspect "$dst" >/dev/null 2>&1; then
    docker tag "$src" "$dst"
    echo "[INFO] 复用镜像 ${src} → ${dst}"
  fi
done
"${COMPOSE[@]}" run --rm migrate
echo "[PASS] 迁移与 RLS 完成"

echo "== 5/5 与备份清单逐项核对 =="
BACKUP_DIR="$SRC" PG_USER="$pg_user" PG_DB="$pg_db" PROJECT="$COMPOSE_PROJECT_NAME" \
  python3 "$ROOT/scripts/restore_verify.py"

echo "== 5b/5 恢复后可用性（在恢复库上起应用，走接口）=="
# 只比行数不够：行数对上但 RLS 没重建、外键错位时照样"看起来恢复成功"。
# 这里用同一份镜像连恢复库、以平台运营员身份读租户与文档。
operator_email="$(env_get PLATFORM_OPERATOR_EMAIL)"
operator_pw="$(env_get PLATFORM_OPERATOR_PASSWORD)"
if [ -n "$operator_email" ] && [ -n "$operator_pw" ]; then
  "${COMPOSE[@]}" run --rm --no-deps \
    -v "$ROOT/scripts:/app/scripts:ro" \
    -e PYTHONPATH=/app/backend \
    -e DATABASE_URL="postgresql+psycopg://${app_role}:${app_pw}@postgres:5432/${pg_db}" \
    -e RLS_ENABLED=1 -e MIGRATE_ON_STARTUP=0 \
    -e RESTORE_OPERATOR_EMAIL="$operator_email" -e RESTORE_OPERATOR_PASSWORD="$operator_pw" \
    backend python /app/scripts/restore_api_check.py
else
  echo "[WARN] 未配置平台运营员，跳过恢复后可用性检查"
fi
