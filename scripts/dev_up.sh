#!/usr/bin/env bash
# 一条命令启动四端：backend(8080) + agent-runtime(8090) + web(5173) + ops-web(5174)
# 依赖：Python 3.12、Node >= 24.9
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# 与后端 config.py 同一判据：只有 <任务目录>/automation-results/ruopu 布局才向上两级。
# 独立目录布局（如 D:/AI_Project/ruopu）向上两级会落到盘符根，读那里的 .env 属意外覆盖。
if [ "$(basename "$(dirname "${ROOT_DIR}")")" = "automation-results" ]; then
  TASK_DIR="$(cd "${ROOT_DIR}/../.." && pwd)"
else
  TASK_DIR="${ROOT_DIR}"
fi
LOG_DIR="${ROOT_DIR}/tmp/logs"
VENV_DIR="${ROOT_DIR}/.venv"

mkdir -p "${LOG_DIR}"
cd "${ROOT_DIR}"

echo "[1/4] 准备 Python 虚拟环境"
if [[ ! -d "${VENV_DIR}" ]]; then
  python -m venv "${VENV_DIR}"
fi
# shellcheck disable=SC1091
source "${VENV_DIR}/Scripts/activate" 2>/dev/null || source "${VENV_DIR}/bin/activate"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r backend/requirements.txt

echo "[2/4] 安装 Node 依赖"
if [[ ! -d "${ROOT_DIR}/agent-runtime/node_modules" ]]; then
  (cd agent-runtime && npm install --no-audit --no-fund)
fi
if [[ ! -d "${ROOT_DIR}/web/node_modules" ]]; then
  (cd web && npm install --no-audit --no-fund)
fi
if [[ ! -d "${ROOT_DIR}/ops-web/node_modules" ]]; then
  (cd ops-web && npm install --no-audit --no-fund)
fi

echo "[3/4] 启动 agent-runtime 与 backend"
# 三端共用同一个数据目录：模型网关的内部服务令牌由 backend 生成后放在
# ${DATA_DIR}/.internal_token，agent-runtime 直接读取，避免两处各生成一份。
DATA_DIR="${ROOT_DIR}/data"
mkdir -p "${DATA_DIR}"
(cd backend && RUOPU_DATA_DIR="${DATA_DIR}" nohup python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 \
  > "${LOG_DIR}/backend.log" 2>&1 & echo $! > "${LOG_DIR}/backend.pid")

for _ in $(seq 1 30); do
  [[ -f "${DATA_DIR}/.internal_token" ]] && break
  sleep 1
done

(cd agent-runtime && RUOPU_DATA_DIR="${DATA_DIR}" MODEL_GATEWAY_URL="http://127.0.0.1:8080" \
  nohup npm start > "${LOG_DIR}/agent-runtime.log" 2>&1 & echo $! > "${LOG_DIR}/agent-runtime.pid")

echo "[4/4] 启动 web 与 ops-web"
(cd web && nohup npm run dev > "${LOG_DIR}/web.log" 2>&1 & echo $! > "${LOG_DIR}/web.pid")
(cd ops-web && nohup npm run dev > "${LOG_DIR}/ops-web.log" 2>&1 & echo $! > "${LOG_DIR}/ops-web.pid")

cat <<EOF

Ruopu 已启动：
  Web       http://127.0.0.1:5173
  运营台    http://127.0.0.1:5174
  API 文档  http://127.0.0.1:8080/api/docs
  健康检查  http://127.0.0.1:8080/api/health
  Agent 运行时 http://127.0.0.1:8090/healthz

环境变量文件：${TASK_DIR}/.env（存在则自动读取）
日志目录：${LOG_DIR}
停止：bash scripts/dev_down.sh
EOF
