#!/usr/bin/env bash
# 停止部署。默认保留数据卷；--purge 连数据一起删（不可恢复）。
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(docker compose --env-file "$ROOT/.env.deploy" -f "$ROOT/deploy/docker-compose.yml")

if [ "${1:-}" = "--purge" ]; then
  "${COMPOSE[@]}" down -v --remove-orphans
  echo "[WARN] 容器与数据卷已删除（pgdata、ruopu-data），无法恢复"
else
  "${COMPOSE[@]}" down --remove-orphans
  echo "[PASS] 已停止，数据卷保留"
fi
