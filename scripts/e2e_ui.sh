#!/usr/bin/env bash
# 交互验收：起一套真实服务，用 Playwright 点四条关键路径。
#
# 为什么单独一条命令、不进默认 CI：
#   它需要真实后端、可写数据库、真实登录态，跑一次约一分钟。放进流水线
#   只会被人注释掉；发版前与 UI 大改后手动跑，才有人真的用。
#
# 与视觉回归的分工：
#   scripts/visual_regression.py  验「长得一样」（像素差）
#   本脚本                         验「点得通」（交互与状态）
#
# 用法：bash scripts/e2e_ui.sh [playwright 参数…]
#   bash scripts/e2e_ui.sh                 # 跑四条
#   bash scripts/e2e_ui.sh e2e/chat.spec.ts  # 只跑一条
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

NODE_BIN="${NODE_BIN:-node}"
PY="${PY:-$ROOT/.venv/Scripts/python.exe}"
[ -x "$PY" ] || PY="python"

API_PORT="${E2E_API_PORT:-8080}"
WEB_PORT="${E2E_WEB_PORT:-5173}"
DB_FILE="$ROOT/tmp/e2e-ui.db"
LOG_DIR="$ROOT/tmp/logs"
mkdir -p "$LOG_DIR" "$ROOT/tmp"

API_PID=""
WEB_PID=""

cleanup() {
  trap - EXIT INT TERM
  [ -n "$WEB_PID" ] && kill "$WEB_PID" 2>/dev/null
  [ -n "$API_PID" ] && kill "$API_PID" 2>/dev/null
  wait 2>/dev/null
  # Windows 上句柄释放比进程退出慢一拍：等到两个端口真正空出来再返回，
  # 否则下一次运行会撞上「旧进程还占着端口 / 库文件被锁」。
  local i
  for i in $(seq 1 20); do
    if ! curl -s -o /dev/null -m 1 "http://127.0.0.1:$API_PORT/api/health" 2>/dev/null \
       && ! curl -s -o /dev/null -m 1 "http://127.0.0.1:$WEB_PORT/" 2>/dev/null; then
      return 0
    fi
    sleep 0.5
  done
}
trap cleanup EXIT INT TERM

port_in_use() { # url
  curl -s -o /dev/null -m 2 "$1" 2>/dev/null
}

wait_for() { # url 名称
  local url="$1" name="$2" i
  for i in $(seq 1 60); do
    if curl -s -o /dev/null -m 2 "$url"; then return 0; fi
    sleep 1
  done
  echo "[FAIL] $name 没起来：$url（日志见 $LOG_DIR/e2e-*.log）" >&2
  return 1
}

if port_in_use "http://127.0.0.1:$API_PORT/api/health"; then
  echo "[FAIL] 端口 $API_PORT 已有后端在跑：先停掉它（如 bash scripts/dev_down.sh），避免复用旧进程与旧库" >&2
  exit 1
fi
if port_in_use "http://127.0.0.1:$WEB_PORT/"; then
  echo "[FAIL] 端口 $WEB_PORT 已有前端在跑：先停掉它（如 bash scripts/dev_down.sh），避免复用旧页面" >&2
  exit 1
fi

echo "== 准备库 =="
for i in $(seq 1 10); do
  rm -f "$DB_FILE" "$DB_FILE-wal" "$DB_FILE-shm" 2>/dev/null && break
  sleep 0.5
done

echo "== 起后端（桩模型，独立库）=="
( cd backend && exec env \
  RUOPU_SKIP_ENV_FILES=1 \
  SALES_MODE=saas \
  SQLITE_PATH="$DB_FILE" \
  MIGRATE_ON_STARTUP=1 \
  SCHEDULER_ENABLED=0 \
  SANDBOX_EXECUTOR=none \
  PYTHONPATH=. "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" \
  > "$LOG_DIR/e2e-api.log" 2>&1 ) &
API_PID=$!

wait_for "http://127.0.0.1:$API_PORT/api/health" "后端" || exit 1

echo "== 起前端 =="
( cd web && exec "$NODE_BIN" node_modules/vite/bin/vite.js --port "$WEB_PORT" --strictPort \
  > "$LOG_DIR/e2e-web.log" 2>&1 ) &
WEB_PID=$!

wait_for "http://127.0.0.1:$WEB_PORT" "前端" || exit 1

echo "== 跑 Playwright（系统 Edge）=="
cd web
E2E_API_URL="http://127.0.0.1:$API_PORT" E2E_WEB_URL="http://127.0.0.1:$WEB_PORT" \
  "$NODE_BIN" node_modules/@playwright/test/cli.js test "$@"
RC=$?

echo
if [ "$RC" -eq 0 ]; then
  echo "[PASS] 交互验收通过（4 条关键路径）"
else
  echo "[FAIL] 交互验收未通过，明细见上方输出" >&2
fi
exit "$RC"
