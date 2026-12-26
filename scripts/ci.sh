#!/usr/bin/env bash
# 一条命令跑完所有能在无外部依赖下跑的关卡。
#
# 为什么需要它：326 个用例 4 分钟就能跑完，但没有 CI 就等于「靠人记得跑」。
# 这个脚本既是流水线的唯一入口，也是本地提交前的一道闸——两者跑同一份逻辑，
# 避免「CI 挂了但本地是绿的」这种口径分裂。
#
# 用法：
#   bash scripts/ci.sh              # 本地：用现成的 .venv / node_modules
#   CI=1 bash scripts/ci.sh         # 流水线：先按锁文件重装依赖再跑
#   SKIP_INSTALL=1 bash scripts/ci.sh
#
# 覆盖：后端全量用例、运行时用例、前端类型检查/单测/构建、运营台单测与构建、
#       FDE 工具单测、五道设计审计、租户过滤静态检查、数字漂移门禁、国际化棘轮。
# 不覆盖（需要外部依赖，另见 docs 与 B 部分说明）：真实模型、PostgreSQL、
#       容器沙箱、OCR、OIDC —— 这些由 scripts/ 下的专项脚本按需执行。
# 设了 RUOPU_TEST_DATABASE_URL（指向已启用 RLS 的 PostgreSQL 测试库）时，
# 额外追加一轮「PostgreSQL + RLS」后端全量用例。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

LOGDIR="${ROOT}/tmp/ci"
mkdir -p "${LOGDIR}"

# 解释器：Windows 的 venv 在 Scripts/，Linux 在 bin/
if [ -x "${ROOT}/.venv/Scripts/python.exe" ]; then
  PY="${ROOT}/.venv/Scripts/python.exe"
elif [ -x "${ROOT}/.venv/bin/python" ]; then
  PY="${ROOT}/.venv/bin/python"
else
  PY="python3"
fi

FAILED=0
RESULTS=()

run() {
  local name="$1"; shift
  local log="${LOGDIR}/$(echo "${name}" | tr ' /' '__').log"
  printf '\n=== %s ===\n' "${name}"
  if "$@" > "${log}" 2>&1; then
    RESULTS+=("PASS  ${name}")
    echo "PASS"
    # 有意义的尾部信息：用例数、耗时、构建产物
    grep -E "passed|failed|Test Files|Tests |built in|四要素|新增 " "${log}" | tail -3 || true
  else
    RESULTS+=("FAIL  ${name}")
    FAILED=1
    echo "FAIL —— 日志：${log}"
    tail -25 "${log}"
  fi
}

if [ "${CI:-0}" = "1" ] && [ "${SKIP_INSTALL:-0}" != "1" ]; then
  run "安装后端依赖（按锁定版本）" bash -c "'${PY}' -m pip install -q -r backend/requirements.txt"
  for app in agent-runtime web ops-web; do
    run "安装 ${app} 依赖（npm ci）" bash -c "cd ${app} && npm ci --no-audit --no-fund"
  done
fi

run "租户过滤静态检查" bash -c "'${PY}' scripts/check_tenant_filters.py"
run "后端全量用例" bash -c "cd backend && '${PY}' -m pytest -q --basetemp=../tmp/pytest-base"
run "运行时用例" bash -c "cd agent-runtime && node --test test/*.test.mjs"
run "前端类型检查" bash -c "cd web && node node_modules/vue-tsc/bin/vue-tsc.js --noEmit -p tsconfig.json"
run "前端单测" bash -c "cd web && node node_modules/vitest/vitest.mjs run"
run "前端构建" bash -c "cd web && node node_modules/vite/bin/vite.js build"
run "运营台类型检查与构建" bash -c "cd ops-web && node node_modules/typescript/bin/tsc --noEmit -p tsconfig.json && node node_modules/vite/bin/vite.js build"
run "运营台单测" bash -c "cd ops-web && node node_modules/vitest/vitest.mjs run"
run "FDE 工具单测" bash -c "'${PY}' tools/fde/tests/test_fde_cli.py"
run "主题审计" bash -c "node design/scripts/audit-theme.mjs web/src"
run "无障碍静态审计" bash -c "node design/scripts/audit-a11y.mjs"
run "界面质量审计" bash -c "node design/scripts/audit-quality.mjs"
run "动效审计" bash -c "node design/scripts/audit-motion.mjs"
run "弹层作用域审计" bash -c "node design/scripts/audit-portal-css.mjs"
run "数字漂移门禁" bash -c "node scripts/gen_facts.mjs --check"
run "国际化棘轮" bash -c "node scripts/check_i18n.mjs"
run "内嵌 widget 构建" bash -c "cd web && node node_modules/vite/bin/vite.js build --config vite.widget.config.ts"

if [ -n "${RUOPU_TEST_DATABASE_URL:-}" ]; then
  run "后端全量用例（PostgreSQL + RLS）" bash -c "cd backend && RUOPU_TEST_RLS=1 RUOPU_TEST_SKIP_SCHEMA=1 '${PY}' -m pytest -q --basetemp=../tmp/pytest-pg"
fi

echo
echo "================ CI 汇总 ================"
for line in "${RESULTS[@]}"; do echo "  ${line}"; done
echo "========================================="

if [ "${FAILED}" -ne 0 ]; then
  echo "失败关卡见上；日志在 tmp/ci/"
  exit 1
fi
echo "全部通过"
