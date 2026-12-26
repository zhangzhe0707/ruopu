#!/usr/bin/env bash
# 一条命令跑完 Ruopu 自测。
#
#   1. 起本地模型替身（tools/mock_llm/server.py，OpenAI 兼容）
#   2. 后端 pytest（真实 FastAPI / SQLAlchemy / SQLite / 真实网关）
#   3. 运行时 node --test（真实 DSH 内核 + 会话落盘 + NDJSON 转换）
#   4. 前端 vitest + vue-tsc + vite build
#   5. 真实起一个后端进程做 HTTP 冒烟（健康检查 + 注册租户 + 工作台聚合）
#   6. 清理自己启动的进程与临时目录；任何一步失败即以非零码退出
#
# 用法：
#   bash scripts/selftest.sh
#   SKIP_FRONTEND=1 bash scripts/selftest.sh
#
set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

STAMP="$(date '+%Y%m%d-%H%M%S')"
WORK_DIR="${ROOT_DIR}/tmp/selftest-${STAMP}"
LOG_DIR="${ROOT_DIR}/tmp/evidence/selftest"
mkdir -p "$WORK_DIR" "$LOG_DIR"

PY="${ROOT_DIR}/.venv/Scripts/python.exe"
[ -x "$PY" ] || PY="${ROOT_DIR}/.venv/bin/python"

NODE_BIN="${NODE_BIN:-node}"
command -v "$NODE_BIN" >/dev/null 2>&1 || NODE_BIN="C:/Users/z.zhang/.elo/runtimes/elo-runtime/dependencies/node/bin/node.exe"

FAILED=0
RESULTS=()
MOCK_PID=""
BACKEND_PID=""

cleanup() {
  if [ -n "$BACKEND_PID" ]; then kill "$BACKEND_PID" 2>/dev/null; fi
  if [ -n "$MOCK_PID" ]; then kill "$MOCK_PID" 2>/dev/null; fi
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

record() {
  RESULTS+=("$(printf '%-22s %-6s %s' "$1" "$2" "$3")")
  if [ "$2" = "FAIL" ]; then FAILED=1; fi
}

free_port() {
  "$PY" -c "import socket;s=socket.socket();s.bind(('127.0.0.1',0));print(s.getsockname()[1]);s.close()"
}

wait_http() {
  local url="$1" limit="${2:-30}" i=0
  while [ "$i" -lt "$limit" ]; do
    if curl -sS -m 2 -o /dev/null "$url" 2>/dev/null; then return 0; fi
    sleep 1
    i=$((i + 1))
  done
  return 1
}

echo "== Ruopu 自测 $(date '+%Y-%m-%d %H:%M:%S') =="
echo "root: $ROOT_DIR"
echo "logs: $LOG_DIR"

MOCK_PORT="$(free_port)"
"$PY" tools/mock_llm/server.py --port "$MOCK_PORT" >"$LOG_DIR/mock-llm.log" 2>&1 &
MOCK_PID=$!
if wait_http "http://127.0.0.1:${MOCK_PORT}/health" 40; then
  record "mock-llm" "PASS" "127.0.0.1:${MOCK_PORT}"
else
  record "mock-llm" "FAIL" "启动失败，见 mock-llm.log"
  printf '%s\n' "${RESULTS[@]}"
  exit 1
fi

export LLM_BASE_URL="http://127.0.0.1:${MOCK_PORT}/v1"
export LLM_API_KEY="mock-selftest-key"
export LLM_MODEL="mock-model"
export LLM_EMBEDDING_MODEL="mock-embed"
export LLM_TIMEOUT_SECONDS="2"
export INTERNAL_SERVICE_TOKEN="selftest-internal-token"
export SALES_MODE="saas"

cd backend
"$PY" -m pytest -q >"$LOG_DIR/backend-pytest.log" 2>&1
BACKEND_RC=$?
cd "$ROOT_DIR"
if [ "$BACKEND_RC" -eq 0 ]; then
  record "backend pytest" "PASS" "$(tail -2 "$LOG_DIR/backend-pytest.log" | tr -d '\r' | tail -1)"
else
  record "backend pytest" "FAIL" "rc=$BACKEND_RC，见 backend-pytest.log"
fi

cd agent-runtime
"$NODE_BIN" --test test/runtime.test.mjs >"$LOG_DIR/runtime-node-test.log" 2>&1
RUNTIME_RC=$?
cd "$ROOT_DIR"
if [ "$RUNTIME_RC" -eq 0 ]; then
  record "runtime node" "PASS" "$(grep -E 'pass [0-9]+' "$LOG_DIR/runtime-node-test.log" | tr -d '\r' | tail -1)"
else
  record "runtime node" "FAIL" "rc=$RUNTIME_RC，见 runtime-node-test.log"
fi

if [ "${SKIP_FRONTEND:-0}" != "1" ]; then
  cd web
  "$NODE_BIN" node_modules/vitest/vitest.mjs run >"$LOG_DIR/frontend-vitest.log" 2>&1
  VITEST_RC=$?
  if [ "$VITEST_RC" -eq 0 ]; then
    record "frontend vitest" "PASS" "$(grep -E 'Tests ' "$LOG_DIR/frontend-vitest.log" | tail -1 | sed 's/\x1b\[[0-9;]*m//g' | tr -d '\r')"
  else
    record "frontend vitest" "FAIL" "见 frontend-vitest.log"
  fi

  "$NODE_BIN" node_modules/vue-tsc/bin/vue-tsc.js --noEmit -p tsconfig.json >"$LOG_DIR/frontend-typecheck.log" 2>&1
  TSC_RC=$?
  if [ "$TSC_RC" -eq 0 ]; then
    record "frontend typecheck" "PASS" "vue-tsc 无错误"
  else
    record "frontend typecheck" "FAIL" "见 frontend-typecheck.log"
  fi

  "$NODE_BIN" node_modules/vite/bin/vite.js build >"$LOG_DIR/frontend-build.log" 2>&1
  BUILD_RC=$?
  if [ "$BUILD_RC" -eq 0 ]; then
    record "frontend build" "PASS" "$(grep -E 'built in' "$LOG_DIR/frontend-build.log" | sed 's/\x1b\[[0-9;]*m//g' | tr -d '\r' | tail -1)"
  else
    record "frontend build" "FAIL" "见 frontend-build.log"
  fi
  cd "$ROOT_DIR"
fi

API_PORT="$(free_port)"
# Git Bash 的 /c/... 路径 Windows 版 Python 打不开，转成原生路径再传给后端
WORK_DIR_NATIVE="$WORK_DIR"
if command -v cygpath >/dev/null 2>&1; then
  WORK_DIR_NATIVE="$(cygpath -w "$WORK_DIR")"
fi
WORK_DIR_NATIVE="${WORK_DIR_NATIVE//\\//}"
export DATABASE_URL="sqlite+pysqlite:///${WORK_DIR_NATIVE}/smoke.db"
export RUOPU_DATA_DIR="${WORK_DIR_NATIVE}/data"

cd backend
"$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" >"$LOG_DIR/smoke-backend.log" 2>&1 &
BACKEND_PID=$!
cd "$ROOT_DIR"

if wait_http "http://127.0.0.1:${API_PORT}/api/health" 60; then
  REG=$(curl -sS -m 20 -X POST "http://127.0.0.1:${API_PORT}/api/auth/register" -H 'content-type: application/json' -d "{\"email\":\"selftest$(date +%s)@local.test\",\"password\":\"Passw0rd!\",\"display_name\":\"自测\",\"tenant_name\":\"自测租户\"}")
  TOKEN=$(printf '%s' "$REG" | "$PY" -c "import sys,json;print(json.load(sys.stdin).get('access_token',''))" 2>/dev/null)
  if [ -n "$TOKEN" ]; then
    OVERVIEW_CODE=$(curl -sS -m 20 -o "$LOG_DIR/smoke-overview.json" -w '%{http_code}' "http://127.0.0.1:${API_PORT}/api/workspace/overview" -H "Authorization: Bearer $TOKEN")
    if [ "$OVERVIEW_CODE" = "200" ]; then
      record "http smoke" "PASS" "health 200 / overview 200"
    else
      record "http smoke" "FAIL" "overview ${OVERVIEW_CODE}"
    fi
  else
    record "http smoke" "FAIL" "注册未返回令牌"
  fi
else
  record "http smoke" "FAIL" "后端未在限时内就绪"
fi

if [ -n "$BACKEND_PID" ]; then kill "$BACKEND_PID" 2>/dev/null; fi
BACKEND_PID=""

echo
echo "== 结果 =="
printf '%s\n' "${RESULTS[@]}"
echo
{
  echo "stamp=$STAMP"
  echo "llm_base_url=$LLM_BASE_URL"
  echo "node=$("$NODE_BIN" -v)"
  echo "python=$("$PY" -V 2>&1)"
  printf '%s\n' "${RESULTS[@]}"
} >"$LOG_DIR/last-run.txt"

if [ "$FAILED" -ne 0 ]; then
  echo "结果：存在失败项（退出码 1）"
  exit 1
fi
echo "结果：全部通过"
exit 0
