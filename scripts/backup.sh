#!/usr/bin/env bash
# 备份：数据库 + ruopu-data 卷 + 一份可核对清单。
#
# 事实核对（2026-11-26 实测，不要凭印象）：上传原文存在 PostgreSQL 的
# `document_blobs`，**不在卷里**；运行时会话在 `runtime_sessions`（会话后端=postgres）
# 或 /data/runtime（会话后端=file）。所以：
#   - 当前生产配置（SESSION_STORE=postgres）下，卷几乎是空的，恢复完整性主要看数据库；
#   - 一旦切回 file 会话后端，卷里就有会话文件，那时卷备份才是必需的。
# 两种情况都备，避免"换了配置却忘了备份对象"。
#
# 输出：backups/<UTC 时间戳>/
#   db.dump            pg_dump 自定义格式（可用 pg_restore 选择性恢复）
#   data.tar.gz        ruopu-data 卷整包
#   manifest.txt       文件大小、sha256、数据库行数快照、版本信息
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env.deploy"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$ROOT/deploy/docker-compose.yml")

# 去掉行尾 \r：.env.deploy 一旦被 Windows 侧编辑器保存成 CRLF，
# 取出的值会带 \r，pg_dump 会拿 "ruopu\r" 当角色名，报「role does not exist」。
env_get() { sed -n "s/^$1=//p" "$ENV_FILE" | head -1 | tr -d '\r'; }

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="${BACKUP_ROOT:-$ROOT/backups}/$stamp"
mkdir -p "$out"

pg_user="$(env_get POSTGRES_USER)"
pg_db="$(env_get POSTGRES_DB)"

echo "== 1/4 数据库 =="
"${COMPOSE[@]}" exec -T postgres pg_dump -U "$pg_user" -d "$pg_db" --format=custom --no-owner \
  > "$out/db.dump"
echo "[PASS] db.dump $(stat -c %s "$out/db.dump") 字节"

echo "== 2/4 数据卷（上传原文 + 运行时会话）=="
# 卷名 = compose 项目名 + 卷名。项目名来自 compose 的 `name:`，但演练/恢复会用
# `-p` 覆盖，所以留一个环境变量出口，避免「备份到空卷」这种不报错的错误。
project="$(sed -n 's/^name:[[:space:]]*//p' "$ROOT/deploy/docker-compose.yml" | head -1)"
volume="${COMPOSE_PROJECT_NAME:-${project:-ruopu}}_ruopu-data"
echo "[INFO] 数据卷 ${volume}"
"${COMPOSE[@]}" exec -T postgres true >/dev/null 2>&1 || {
  echo "[FAIL] postgres 未运行，无法确认数据卷内容"; exit 1;
}
docker run --rm -v "${volume}:/src:ro" -v "$out":/out alpine:3.20 \
  tar -czf /out/data.tar.gz -C /src . 2>/dev/null
echo "[PASS] data.tar.gz $(stat -c %s "$out/data.tar.gz") 字节"

echo "== 3/4 清单 =="
{
  echo "created_at_utc=$stamp"
  echo "database=$pg_db user=$pg_user"
  echo "git_commit=$("$(command -v git)" -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
  echo "schema_migrations=$("${COMPOSE[@]}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -tA -c "select count(*) from schema_migrations" | tr -d '\r')"
  for table in tenants users documents chunks chat_sessions chat_messages audit_logs usage_records runtime_sessions runtime_turns; do
    count=$("${COMPOSE[@]}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -tA -c "select count(*) from $table" 2>/dev/null | tr -d '\r' || echo "n/a")
    echo "rows.$table=$count"
  done
  # 原文在库里：单独记字节数，恢复时逐字节比对，避免"行数对上但内容丢了"
  echo "blob_bytes=$("${COMPOSE[@]}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -tA -c \
    "select coalesce(sum(octet_length(data)),0) from document_blobs" | tr -d '\r')"
  sha256sum "$out/db.dump" "$out/data.tar.gz" | sed "s|$out/||"
} > "$out/manifest.txt"
echo "[PASS] manifest.txt"

echo "== 4/4 保留策略 =="
keep="${BACKUP_KEEP:-7}"
ls -1dt "$ROOT"/backups/*/ 2>/dev/null | tail -n +$((keep + 1)) | while read -r old; do
  rm -rf "$old"
  echo "[INFO] 清理过期备份 $(basename "$old")"
done

echo
echo "备份完成：$out"
grep -E '^(rows\.|schema_migrations)' "$out/manifest.txt"
