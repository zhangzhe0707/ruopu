#!/usr/bin/env bash
# Ruopu 六阶段部署引擎。
#
# 阶段（顺序即依赖）：
#   preflight  预检：主机、资源、端口、网络、时钟、Docker、配置初检
#   artifacts  制品就绪：镜像构建/校验、离线包校验
#   data       数据层：PostgreSQL 启动、迁移、RLS 自检
#   app        应用层：backend / agent-runtime / web（saas 含 ops-web）
#   edge       入口层：TLS 证书、edge 渲染、入口健康
#   verify     验证：就绪、首个管理员、端到端冒烟
#
# 与旧版 deploy_up.sh 的关系：本脚本是唯一实现，deploy_up.sh 退化为薄壳。
# 原有参数与默认行为保持不变；新增 --plan / --from / --resume / --rollback / --upgrade。
#
# 状态目录（默认 <项目>/fde，可用 FDE_STATE_DIR 覆盖）：
#   fde/state/runs/<run>/journal.jsonl      阶段流水（含耗时、退出码、脱敏摘要）
#   fde/state/runs/<run>/events.jsonl       供 CLI 上报的结构化事件
#   fde/state/runs/<run>/logs/<stage>.log   原始阶段日志（含密钥的行在摘要时脱敏）
#   fde/state/runs/<run>/report.{md,json}   部署报告
#   fde/state/snapshots/<snap>/             快照（配置、证书、渲染产物、镜像 tag、数据备份）
#   fde/state/last-run.state                最近一次运行的阶段状态，供 --resume 使用
#
# 为什么用 bash：目标机（含内网离线机）只保证有 docker/compose/openssl/curl，
# python3 都可能没有；引擎不能成为新的前置依赖。
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env.deploy"
# 统一行尾：Windows 侧编辑器把 .env.deploy 存成 CRLF 后，取出的每个值都带 \r，
# 表现为「口令不对」「角色不存在」这类看似无关的故障。这里就地归一，
# 比要求使用者记得「用 LF 保存」可靠。
if [ -f "$ENV_FILE" ]; then sed -i 's/\r$//' "$ENV_FILE"; fi
COMPOSE_FILE="$ROOT/deploy/docker-compose.yml"
SPLIT_COMPOSE="$ROOT/deploy/docker-compose.split.yml"
PROXY_COMPOSE="$ROOT/deploy/docker-compose.proxy.yml"
FDE_DIR="${FDE_STATE_DIR:-$ROOT/fde}"
STATE_DIR="$FDE_DIR/state"
RUNS_DIR="$STATE_DIR/runs"
SNAP_DIR="$STATE_DIR/snapshots"
REPORT_DIR="$STATE_DIR/runs"
IMAGES=(ruopu-backend:latest ruopu-migrate:latest ruopu-agent-runtime:latest ruopu-web:latest ruopu-ops-web:latest)
STAGES=(preflight artifacts data app edge verify)
STAGE_MUTATING=(artifacts data app edge verify)

MODE_FLAG=""
SKIP_BUILD=0
SKIP_RUNTIME_BUILD=0
ALLOW_STUB_FLAG=""
OFFLINE=0
PLAN_ONLY=0
PROFILE_ONLY=0
JSON_OUT=0
FROM_STAGE=""
RESUME=0
ROLLBACK_ID=""
ROLLBACK_DATA=0
UPGRADE=0
VERSION_TO=""
DATA_HOST=""
PROXY_URL=""
POSTGRES_REMOTE_HOST=""
POSTGRES_REMOTE_PORT=""
SNAPSHOT_DATA="${FDE_SNAPSHOT_DATA:-1}"
KEEP_SNAPSHOTS="${FDE_KEEP_SNAPSHOTS:-5}"

RUN_ID=""
RUN_DIR=""
JOURNAL=""
EVENTS=""
LOG_DIR=""
RUN_KIND="install"
STARTED_AT=""
FAILED_STAGE=""
PRE_SNAPSHOT=""
# run_stage 的退出码走变量而不是返回值：它在返回前会把 errexit 重新打开，
# 直接 `return 非零` 时 errexit 已经生效，调用方的 `set +e` 拦不住——主流程会
# 在那一刻整体退出，失败分支（写报告、升级失败自动回滚）永远执行不到。
STAGE_RC=0
# 升级失败时自动回滚的结果，写进报告：失败报告如果只说"失败"，运维会以为
# 现场还停在坏版本上，实际可能已经回到旧版本了。
ROLLBACK_RESULT=""

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

log() { printf '%s\n' "$*"; }
# 给"stdout 要留给返回值"的函数用：snapshot_take 的 stdout 只该有快照 ID，
# 它的进度日志一律走 stderr，否则 `$(snapshot_take ...)` 会把日志一起收走。
logerr() { printf '%s\n' "$*" >&2; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
die() { local code="${2:-4}"; printf '[FAIL] %s\n' "$1" >&2; exit "$code"; }

usage() {
  cat <<'EOF'
用法: deploy_engine.sh [选项]

形态：
  --private              单客户私有化（默认）
  --saas                 多租户 SaaS（含运营台）
  --with-ops             等同 saas
制品：
  --skip-build           镜像已就绪，只校验不构建
  --skip-runtime-build   已有 agent-runtime 镜像时跳过构建
  --offline              离线模式（等同 --skip-build，并校验离线包清单）
  --allow-stub           未接模型时允许桩通道（不能作为交付证据）
流程：
  --plan                 只打印阶段计划与前置检查项，不执行
  --profile-only         只生成目标机画像（fde.host.json）后退出，便于交付前核对
  --json                 与 --plan 连用，输出 JSON
  --from <stage>         从指定阶段开始（preflight|artifacts|data|app|edge|verify）
  --resume               从上次失败的阶段续跑，跳过指纹未变的已完成阶段
  --upgrade              升级路径：预备份 → 快照 → 迁移 → 应用层 → 验证，失败自动回滚
  --version <v>          记录目标版本（升级/补丁）
  --rollback <snap>      回滚到快照（snap-… 或 latest）
  --rollback-data        回滚时一并恢复数据库（危险，需显式开启）
  --no-snapshot-data     快照不打包数据库/数据卷（默认会打包）
目标机：
  --data-host <h[:p]>    双机形态：数据层放在独立节点，仅应用节点与数据节点分离
  --proxy <url>          显式指定代理（同时作用于构建期与运行期）
EOF
}

for arg in "$@"; do
  case "$arg" in
    --private) MODE_FLAG="private" ;;
    --saas) MODE_FLAG="saas" ;;
    --with-ops) MODE_FLAG="${MODE_FLAG:-saas}" ;;
    --allow-stub) ALLOW_STUB_FLAG="1" ;;
    --offline) OFFLINE=1; SKIP_BUILD=1 ;;
    --skip-build) SKIP_BUILD=1 ;;
    --skip-runtime-build) SKIP_RUNTIME_BUILD=1 ;;
    --plan) PLAN_ONLY=1 ;;
    --profile-only) PROFILE_ONLY=1 ;;
    --json) JSON_OUT=1 ;;
    --resume) RESUME=1 ;;
    --upgrade) UPGRADE=1 ;;
    --rollback) ROLLBACK_ID="__NEXT__" ;;
    --rollback=*) ROLLBACK_ID="${arg#--rollback=}" ;;
    --rollback-data) ROLLBACK_DATA=1 ;;
    --no-snapshot-data) SNAPSHOT_DATA=0 ;;
    --from) FROM_STAGE="__NEXT__" ;;
    --from=*) FROM_STAGE="${arg#--from=}" ;;
    --version) VERSION_TO="__NEXT__" ;;
    --version=*) VERSION_TO="${arg#--version=}" ;;
    --data-host) DATA_HOST="__NEXT__" ;;
    --data-host=*) DATA_HOST="${arg#--data-host=}" ;;
    --proxy) PROXY_URL="__NEXT__" ;;
    --proxy=*) PROXY_URL="${arg#--proxy=}" ;;
    -h|--help) usage; exit 0 ;;
    *)
      if [ "$FROM_STAGE" = "__NEXT__" ]; then FROM_STAGE="$arg"; FROM_STAGE="${FROM_STAGE#--from=}";
      elif [ "$ROLLBACK_ID" = "__NEXT__" ]; then ROLLBACK_ID="$arg";
      elif [ "$VERSION_TO" = "__NEXT__" ]; then VERSION_TO="$arg";
      elif [ "$DATA_HOST" = "__NEXT__" ]; then DATA_HOST="$arg";
      elif [ "$PROXY_URL" = "__NEXT__" ]; then PROXY_URL="$arg";
      else printf '未知参数：%s\n' "$arg" >&2; exit 2; fi
      ;;
  esac
done
[ "$FROM_STAGE" = "__NEXT__" ] && { echo "缺少 --from 的阶段名" >&2; exit 2; }
[ "$ROLLBACK_ID" = "__NEXT__" ] && { echo "缺少 --rollback 的快照 ID" >&2; exit 2; }
[ "$VERSION_TO" = "__NEXT__" ] && { echo "缺少 --version 的值" >&2; exit 2; }
[ "$DATA_HOST" = "__NEXT__" ] && { echo "缺少 --data-host 的主机" >&2; exit 2; }
[ "$PROXY_URL" = "__NEXT__" ] && { echo "缺少 --proxy 的地址" >&2; exit 2; }
if [ -n "$DATA_HOST" ]; then
  case "$DATA_HOST" in
    *:*) POSTGRES_REMOTE_HOST="${DATA_HOST%%:*}"; POSTGRES_REMOTE_PORT="${DATA_HOST##*:}" ;;
    *)   POSTGRES_REMOTE_HOST="$DATA_HOST"; POSTGRES_REMOTE_PORT="5432" ;;
  esac
  case "$POSTGRES_REMOTE_PORT" in
    ''|*[!0-9]*) echo "--data-host 的端口必须是数字：$DATA_HOST" >&2; exit 2 ;;
  esac
  FDE_SPLIT_MODE=1
fi
if [ -n "$FROM_STAGE" ]; then
  case " ${STAGES[*]} " in
    *" $FROM_STAGE "*) ;;
    *) echo "未知阶段：$FROM_STAGE（可选：${STAGES[*]}）" >&2; exit 2 ;;
  esac
fi

# 桩开关在参数解析后落成普通变量：既要写进 .env.deploy，也参与
# "这次验收是否要求真实模型"的判断，不能只活在生成文件的文本里。
ALLOW_STUB="${ALLOW_STUB_FLAG:-0}"

jesc() {
  local s="${1-}"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/ }"
  printf '%s' "$s"
}

now_ms() { date +%s%3N 2>/dev/null || echo $(( $(date +%s) * 1000 )); }
sha_of() { if [ -f "$1" ]; then sha256sum "$1" | cut -d' ' -f1; else printf 'none'; fi; }
sha_stream() { sha256sum | cut -d' ' -f1; }
utc_stamp() { date -u +%Y%m%dT%H%M%SZ; }

env_get() { sed -n "s/^$1=//p" "$ENV_FILE" 2>/dev/null | head -1 | tr -d '\r'; }
env_get_file() { sed -n "s/^$2=//p" "$1" 2>/dev/null | head -1 | tr -d '\r'; }
set_env() {
  if grep -q "^$1=" "$ENV_FILE" 2>/dev/null; then
    sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE"
  fi
}
rand() { openssl rand -hex "$1"; }
mail_for() { if [[ "$2" == *.* ]]; then printf '%s@%s' "$1" "$2"; else printf '%s@%s.local' "$1" "$2"; fi; }

compose() {
  local args=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
  if [ -f "$SPLIT_COMPOSE" ] && [ "${FDE_SPLIT_MODE:-0}" = "1" ]; then
    args+=(-f "$SPLIT_COMPOSE")
  fi
  if [ -f "$PROXY_COMPOSE" ] && [ -n "$(env_get HTTP_PROXY)" ]; then
    args+=(-f "$PROXY_COMPOSE")
  fi
  # compose 的插值优先级是「shell 环境 > --env-file」，而 .env.deploy 才是这次部署
  # 的唯一事实来源。宿主机上恰好导出了 HTTP_PROXY（常见于开发机/WSL）时，
  # 代理会被 shell 里那个覆盖掉——实际踩到的就是「配了 172.18.0.1，容器里却是
  # 127.0.0.1:10829」，容器内不可达，后端出网挂住、入口 502。
  # 这里把代理变量从子进程环境里摘掉，强制以 .env.deploy 为准。
  env -u HTTP_PROXY -u HTTPS_PROXY -u NO_PROXY -u http_proxy -u https_proxy \
    "${args[@]}" "$@"
}

redact() {
  sed -E 's/((PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)[A-Z_]*=)[^[:space:]]+/\1***/g' \
    | sed -E 's/(fde_[0-9a-f]{10}_)[0-9a-f]+/\1***/g'
}

port_in_use() {
  local p="$1"
  # 必须带超时：客户机上端口被防火墙 DROP 时，裸 /dev/tcp 会一直挂着，
  # 预检就永远跑不完（这在加固过的内网里是常态，不是异常）。
  timeout 2 bash -c "(exec 3<>/dev/tcp/127.0.0.1/${p})" >/dev/null 2>&1
}

pick_port() {
  local port="$1" label="$2"
  if [ "$(id -u)" != "0" ] && [ "$port" -lt 1024 ]; then
    warn "${label}=${port} 低于 1024 且当前非 root：改到 1024 以上"
    port=1024
  fi
  local start="$port"
  while port_in_use "$port"; do
    port=$((port + 1))
    [ $((port - start)) -gt 200 ] && die "${label} 在 ${start} 之后 200 个端口都被占用" 3
  done
  printf '%s' "$port"
}

image_id() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null || printf 'missing'; }

# 端口"被占用"有两种：别人占的（要避让）和自己这套栈占的（正常，不能动）。
# 只按 in-use 判断会让每次重跑都把整套端口往后挪一格。
port_owned_by_project() {
  local p="$1"
  docker ps --filter "label=com.docker.compose.project=ruopu" --format '{{.Ports}}' 2>/dev/null \
    | tr ',' '\n' | grep -qE "(:|^)${p}->"
}

env_default_port() {
  case "$1" in
    WEB_PORT) printf '3000' ;;
    OPS_PORT) printf '3001' ;;
    TLS_PORT) printf '8443' ;;
    TLS_OPS_PORT) printf '8444' ;;
    HTTP_REDIRECT_PORT) printf '8088' ;;
    MOCK_LLM_PORT) printf '18101' ;;
  esac
}

# 端口探测与自动避让：新建与复用 .env.deploy 都走同一条路径，
# 冲突则改写配置并留下映射，非 root 一律避开 1024 以下。
ensure_ports() {
  local key cur base new reason floor=0 changed=0 entries="" map="$STATE_DIR/port-map.json"
  [ "$(id -u)" = "0" ] || floor=1024
  for key in WEB_PORT OPS_PORT TLS_PORT TLS_OPS_PORT HTTP_REDIRECT_PORT MOCK_LLM_PORT; do
    base="$(env_default_port "$key")"
    cur="$(env_get "$key")"; [ -z "$cur" ] && cur="$base"
    new="$cur"; reason="keep"
    if [ "$floor" -gt 0 ] && [ "$cur" -lt "$floor" ]; then
      new="$(pick_port "$floor" "$key")"; reason="nonroot-lowport"
    elif port_in_use "$cur" && ! port_owned_by_project "$cur"; then
      new="$(pick_port "$((cur + 1))" "$key")"; reason="conflict"
    fi
    if [ "$new" != "$cur" ]; then
      set_env "$key" "$new"
      changed=1
      warn "端口 ${key}：${cur} → ${new}（${reason}）"
    fi
    entries="${entries}${entries:+,}{\"key\":\"${key}\",\"default\":\"${base}\",\"before\":\"${cur}\",\"after\":\"${new}\",\"action\":\"${reason}\"}"
  done
  printf '{"decisions":[%s]}\n' "$entries" > "$map.tmp" && mv "$map.tmp" "$map"
  if [ "$changed" = "1" ]; then
    # 端口变了，CORS 白名单必须跟着走，否则浏览器侧会被自己拦住。
    local server_name
    server_name="$(env_get SERVER_NAME)"
    set_env CORS_ORIGINS "https://${server_name}:$(env_get TLS_PORT),http://localhost:$(env_get WEB_PORT),http://127.0.0.1:$(env_get WEB_PORT)"
    log "[PASS] 端口避让已写入 .env.deploy（映射见 $map）"
  fi
}

# 代理：可显式指定，也可继承宿主环境里"容器能到达"的那个。
# 回环地址（127.0.0.1/localhost）的代理在容器网络里指向容器自身，默认不注入，
# 免得"配了代理反而连不上"——这类场景请用 --proxy 指到宿主可达地址。
proxy_setup() {
  local url="${PROXY_URL:-}" auto no_proxy_list
  if [ -z "$url" ]; then
    auto="${HTTPS_PROXY:-${https_proxy:-${HTTP_PROXY:-${http_proxy:-}}}}"
    case "$auto" in
      *127.0.0.1*|*localhost*) auto="" ;;
    esac
    url="$auto"
  fi
  no_proxy_list="${NO_PROXY:-${no_proxy:-localhost,127.0.0.1,::1,postgres,backend,migrate,agent-runtime,web,ops-web,edge}}"
  if [ -n "$url" ]; then
    set_env HTTP_PROXY "$url"
    set_env HTTPS_PROXY "$url"
    set_env NO_PROXY "$no_proxy_list"
    log "[PASS] 代理已注入构建期与运行期：${url}（NO_PROXY=${no_proxy_list}）"
  else
    set_env HTTP_PROXY ""
    set_env HTTPS_PROXY ""
    log "[INFO] 未启用代理（宿主代理若在回环地址上，容器内不可达，默认不注入）"
  fi
}
image_ids() { local name; for name in "${IMAGES[@]}"; do printf '%s=%s\n' "$name" "$(image_id "$name")"; done; }
migrations_digest() {
  find "$ROOT/backend/migrations" -name '*.sql' -type f -print0 2>/dev/null \
    | sort -z | xargs -0 cat 2>/dev/null | sha_stream
}
env_subset_digest() {
  local key; for key in "$@"; do printf '%s=%s\n' "$key" "$(env_get "$key")"; done | sha_stream
}
env_ports_digest() {
  env_subset_digest WEB_PORT OPS_PORT TLS_PORT TLS_OPS_PORT HTTP_REDIRECT_PORT MOCK_LLM_PORT SALES_MODE SERVER_NAME
}

stage_index() {
  local name="$1" i
  for i in "${!STAGES[@]}"; do [ "${STAGES[$i]}" = "$name" ] && { printf '%s' "$i"; return 0; }; done
  printf '%s' -1
}

stage_title() {
  case "$1" in
    preflight) printf '预检' ;;
    artifacts) printf '制品就绪' ;;
    data) printf '数据层' ;;
    app) printf '应用层' ;;
    edge) printf '入口层' ;;
    verify) printf '验证' ;;
    *) printf '%s' "$1" ;;
  esac
}

stage_preconditions() {
  case "$1" in
    preflight) printf 'Docker 守护进程可用、compose v2、openssl/curl、磁盘与内存基线、端口可用性、.env.deploy 可生成或复用' ;;
    artifacts) printf '预检通过；镜像可构建或已就绪；离线包 SHA256SUMS 可校验' ;;
    data) printf '制品就绪；PostgreSQL 可启动；迁移镜像可用' ;;
    app) printf '数据层迁移与 RLS 自检通过；backend/agent-runtime/web 镜像可用' ;;
    edge) printf 'TLS 证书就位；入口模板可渲染；应用层健康' ;;
    verify) printf '三条入口可达；RLS 生效；首个管理员可创建；冒烟脚本可运行' ;;
  esac
}

stage_artifacts_list() {
  case "$1" in
    preflight) printf '.env.deploy、fde/state/host-profile.json、fde/state/port-map.json' ;;
    artifacts) printf '5 个应用镜像、离线包校验结果' ;;
    data) printf 'postgres 容器、迁移版本、RLS 自检结果' ;;
    app) printf 'backend/agent-runtime/web 容器（saas 含 ops-web）' ;;
    edge) printf 'deploy/tls 证书、deploy/edge-rendered 配置、edge 容器' ;;
    verify) printf '就绪结果、管理员初始化、冒烟 PASS/FAIL、部署报告' ;;
  esac
}

# ---------------------------------------------------------------------------
# 运行目录、journal、事件
# ---------------------------------------------------------------------------

init_run() {
  mkdir -p "$RUNS_DIR" "$SNAP_DIR"
  RUN_ID="$(date -u +%Y%m%dT%H%M%S)-$$"
  RUN_DIR="$RUNS_DIR/$RUN_ID"
  JOURNAL="$RUN_DIR/journal.jsonl"
  EVENTS="$RUN_DIR/events.jsonl"
  LOG_DIR="$RUN_DIR/logs"
  mkdir -p "$LOG_DIR"
  STARTED_AT="$(date -u +%FT%TZ)"
  : > "$JOURNAL"
  : > "$EVENTS"
  printf '%s\n' "$RUN_ID" > "$STATE_DIR/latest-run"
}

journal_append() { # stage status exit_code duration fingerprint log_digest blocker
  printf '{"ts":"%s","run_id":"%s","stage":"%s","stage_title":"%s","status":"%s","exit_code":%s,"duration_ms":%s,"fingerprint":"%s","log_digest":"%s","blocker":"%s"}\n' \
    "$(date -u +%FT%TZ)" "$RUN_ID" "$1" "$(stage_title "$1")" "$2" "${3:-0}" "${4:-0}" "${5:-}" "${6:-}" "$(jesc "${7-}")" \
    >> "$JOURNAL"
}

event_emit() { # stage status attempt duration_ms blocker
  local event_id="${RUN_ID}-$1-$2"
  printf '{"event_id":"%s","stage":"%s","status":"%s","attempt":%s,"duration_ms":%s,"blocker":"%s","occurred_at_ms":%s}\n' \
    "$(jesc "$event_id")" "$1" "$2" "${3:-1}" "${4:-0}" "$(jesc "${5-}")" "$(now_ms)" \
    >> "$EVENTS"
}

state_write() { # stage status fingerprint
  local file="$STATE_DIR/last-run.state"
  touch "$file"
  grep -v "^$1|" "$file" > "$file.tmp" 2>/dev/null || true
  printf '%s|%s|%s\n' "$1" "$2" "$3" >> "$file.tmp"
  mv "$file.tmp" "$file"
}

state_get() { # stage -> "status|fp"
  local file="$STATE_DIR/last-run.state"
  [ -f "$file" ] || { printf ''; return 0; }
  awk -F'|' -v s="$1" '$1==s {print $2"|"$3}' "$file" | tail -1
}

# ---------------------------------------------------------------------------
# 指纹
# ---------------------------------------------------------------------------

host_profile_core() {
  local os_id="unknown" os_like="" os_name="unknown"
  if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    os_id="$(. /etc/os-release && printf '%s' "${ID:-unknown}")"
    # shellcheck disable=SC1091
    os_like="$(. /etc/os-release && printf '%s' "${ID_LIKE:-}")"
    # shellcheck disable=SC1091
    os_name="$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-unknown}")"
  fi
  local family="linux"
  case "$os_id $os_like" in
    *kylin*|*neokylin*) family="kylin" ;;
    *uniontech*|*deepin*|*uos*) family="uniontech" ;;
    *openeuler*|*euler*) family="openeuler" ;;
    *centos*|*rhel*|*fedora*) family="rhel" ;;
    *debian*|*ubuntu*) family="debian" ;;
  esac
  printf 'os_id=%s\n' "$os_id"
  printf 'os_like=%s\n' "$os_like"
  printf 'os_name=%s\n' "$os_name"
  printf 'os_family=%s\n' "$family"
  printf 'kernel=%s\n' "$(uname -r)"
  printf 'root=%s\n' "$([ "$(id -u)" = "0" ] && echo yes || echo no)"
  printf 'cpus=%s\n' "$(nproc 2>/dev/null || echo 1)"
  printf 'mem_mb=%s\n' "$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
  printf 'disk_gb=%s\n' "$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2 {printf "%d", $4/1024/1024}' || echo 0)"
  printf 'docker=%s\n' "$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo unavailable)"
  printf 'compose=%s\n' "$(docker compose version --short 2>/dev/null || echo unavailable)"
  printf 'proxy_http=%s\n' "${HTTP_PROXY:-${http_proxy:-}}"
  printf 'proxy_https=%s\n' "${HTTPS_PROXY:-${https_proxy:-}}"
  printf 'proxy_no=%s\n' "${NO_PROXY:-${no_proxy:-}}"
  printf 'data_host=%s\n' "${FDE_DATA_DOCKER_HOST:-}"
  printf 'split_mode=%s\n' "${FDE_SPLIT_MODE:-0}"
  # 以下为稳定字段：只描述机器与配置，不做网络探测——预检指纹要用它，
  # 一旦把会漂移的时钟偏差、联网状态混进来，每次 --plan 的指纹都不一样。
  if [ -f /sys/fs/cgroup/cgroup.controllers ]; then
    printf 'cgroup=v2\n'
  elif [ -d /sys/fs/cgroup/memory ]; then
    printf 'cgroup=v1\n'
  else
    printf 'cgroup=unknown\n'
  fi
  printf 'tz=%s\n' "$(cat /etc/timezone 2>/dev/null || date +%Z 2>/dev/null || echo unknown)"
  printf 'docker_group=%s\n' "$(id -nG 2>/dev/null | tr ' ' '\n' | grep -qx docker && echo yes || echo no)"
  printf 'state_dir=%s\n' "$STATE_DIR"
  printf 'state_dir_owner=%s\n' "$(stat -c '%u:%g' "$STATE_DIR" 2>/dev/null || echo unknown)"
  # 镜像源与"实际注入的代理"都以 .env.deploy 为准；进程环境里通常没有这两个变量。
  local pip_i npm_r injected_proxy
  pip_i="${PIP_INDEX:-$(env_get_file "$ENV_FILE" PIP_INDEX 2>/dev/null)}"
  npm_r="${NPM_REGISTRY:-$(env_get_file "$ENV_FILE" NPM_REGISTRY 2>/dev/null)}"
  injected_proxy="$(env_get_file "$ENV_FILE" HTTP_PROXY 2>/dev/null)"
  printf 'pip_index=%s\n' "$pip_i"
  printf 'npm_registry=%s\n' "$npm_r"
  printf 'proxy_injected=%s\n' "$injected_proxy"
  printf 'mode=%s\n' "$([ "${FDE_SPLIT_MODE:-0}" = "1" ] && echo split || echo single)"
  printf 'data_node=%s\n' "${POSTGRES_REMOTE_HOST:-}"
}

# 运行时画像：会随时间/网络变化的量，只进 fde.host.json，不进指纹。
host_profile_runtime() {
  printf 'clock_skew_s=%s\n' "$(clock_skew_seconds)"
  printf 'online=%s\n' "$(probe_online)"
}

clock_skew_seconds() {
  # 用一次 HEAD 响应里的 Date 头对齐时钟；拿不到就记 unknown，不假装是 0。
  local hdr srv loc
  hdr="$(curl -sI --max-time 4 "${LLM_BASE_URL:-https://api.deepseek.com}" 2>/dev/null \
    | tr -d '\r' | sed -n 's/^[Dd]ate: //p' | head -1)"
  [ -n "$hdr" ] || { printf 'unknown'; return 0; }
  srv="$(date -u -d "$hdr" +%s 2>/dev/null)" || { printf 'unknown'; return 0; }
  loc="$(date -u +%s)"
  printf '%s' "$((srv - loc))"
}

probe_online() {
  local url="${NPM_REGISTRY:-https://registry.npmmirror.com}"
  if curl -sI --max-time 3 "$url" >/dev/null 2>&1; then printf 'yes'; else printf 'no'; fi
}

# 缺依赖时只给可执行指引，不动系统：客户机上擅自 apt/yum install 是运维事故。
docker_install_guidance() {
  local family="$1"
  printf '按发行版安装 Docker Engine + compose v2 插件（需要 root 或 sudo，本脚本不会代跑）：\n' >&2
  case "$family" in
    debian)
      printf '  apt-get update && apt-get install -y docker.io docker-compose-v2\n' >&2
      printf '  systemctl enable --now docker && usermod -aG docker "$USER"\n' >&2
      ;;
    rhel)
      printf '  dnf install -y dnf-plugins-core && dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo\n' >&2
      printf '  dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin\n' >&2
      printf '  systemctl enable --now docker && usermod -aG docker "$USER"\n' >&2
      ;;
    kylin|uniontech|openeuler)
      printf '  优先用发行版自带仓库：yum/dnf install -y docker docker-compose-plugin（麒麟/统信/openEuler 常见包名）\n' >&2
      printf '  若仓库无 compose v2：从 https://github.com/docker/compose/releases 取对应架构二进制放到 /usr/libexec/docker/cli-plugins/\n' >&2
      printf '  systemctl enable --now docker && usermod -aG docker "$USER"\n' >&2
      ;;
    *)
      printf '  参考 https://docs.docker.com/engine/install/ 与 https://docs.docker.com/compose/install/linux/\n' >&2
      ;;
  esac
  printf '装完后重新执行：bash scripts/deploy_up.sh\n' >&2
}

host_profile_json() {
  local first=1 key value
  printf '{'
  while IFS='=' read -r key value; do
    [ -z "$key" ] && continue
    [ "$first" = "1" ] || printf ','
    first=0
    printf '"%s":"%s"' "$(jesc "$key")" "$(jesc "$value")"
  done < <(host_profile_core)
  printf '}'
}

# JSON 字符串字面量（带引号）。函数不能用 local 定义，单独放文件级。
jstr() { printf '"%s"' "$(jesc "${1-}")"; }

# fde.host.json：交付物里的目标机画像。稳定字段与运行时字段分开存，
# 交付时看到的是"这台机器什么样"，而不是某一次预检的瞬时值。
host_profile_write_json() {
  local out="$STATE_DIR/fde.host.json" tmp="$STATE_DIR/fde.host.json.tmp"
  declare -A p=()
  local key value
  while IFS='=' read -r key value; do
    [ -z "$key" ] && continue
    p["$key"]="$value"
  done < <(host_profile_core; host_profile_runtime)
  {
    printf '{\n'
    printf '  "generated_at": %s,\n' "$(jstr "$(date -u +%FT%TZ)")"
    printf '  "host": {"os_id":%s,"os_like":%s,"os_name":%s,"os_family":%s,"kernel":%s,"cgroup":%s,"root":%s,"cpus":%s,"mem_mb":%s,"disk_gb":%s,"tz":%s},\n' \
      "$(jstr "${p[os_id]}")" "$(jstr "${p[os_like]}")" "$(jstr "${p[os_name]}")" "$(jstr "${p[os_family]}")" \
      "$(jstr "${p[kernel]}")" "$(jstr "${p[cgroup]}")" "$(jstr "${p[root]}")" "$(jstr "${p[cpus]}")" \
      "$(jstr "${p[mem_mb]}")" "$(jstr "${p[disk_gb]}")" "$(jstr "${p[tz]}")"
    printf '  "docker": {"version":%s,"compose":%s,"group":%s},\n' \
      "$(jstr "${p[docker]}")" "$(jstr "${p[compose]}")" "$(jstr "${p[docker_group]}")"
    printf '  "deploy": {"mode":%s,"split_mode":%s,"data_node":%s,"state_dir":%s,"state_dir_owner":%s},\n' \
      "$(jstr "${p[mode]}")" "$(jstr "${p[split_mode]}")" "$(jstr "${p[data_node]}")" \
      "$(jstr "${p[state_dir]}")" "$(jstr "${p[state_dir_owner]}")"
    # proxy_http/https 是宿主上探测到的代理；proxy_injected 才是真正写进部署配置、
    # 会进容器的那个值（回环代理默认不注入，两者常常不同）。
    printf '  "net": {"proxy_http":%s,"proxy_https":%s,"proxy_no":%s,"proxy_injected":%s,"pip_index":%s,"npm_registry":%s},\n' \
      "$(jstr "${p[proxy_http]}")" "$(jstr "${p[proxy_https]}")" "$(jstr "${p[proxy_no]}")" \
      "$(jstr "${p[proxy_injected]}")" "$(jstr "${p[pip_index]}")" "$(jstr "${p[npm_registry]}")"
    printf '  "runtime": {"clock_skew_s":%s,"online":%s}\n' \
      "$(jstr "${p[clock_skew_s]}")" "$(jstr "${p[online]}")"
    printf '}\n'
  } > "$tmp" && mv "$tmp" "$out"
}

fp_stage() {
  case "$1" in
    preflight) { sha_of "$ENV_FILE"; host_profile_core; } | sha_stream ;;
    artifacts) { sha_of "$ENV_FILE"; sha_of "$COMPOSE_FILE"; image_ids; } | sha_stream ;;
    data)
      {
        env_subset_digest POSTGRES_USER POSTGRES_DB POSTGRES_PASSWORD RUOPU_APP_PASSWORD RUOPU_APP_ROLE SALES_MODE
        migrations_digest
        image_id ruopu-migrate:latest
      } | sha_stream
      ;;
    app) { sha_of "$ENV_FILE"; sha_of "$COMPOSE_FILE"; image_ids; } | sha_stream ;;
    edge)
      {
        env_ports_digest
        sha_of "$ROOT/deploy/tls/fullchain.pem"
        sha_of "$ROOT/deploy/tls/privkey.pem"
        cat "$ROOT"/deploy/edge-rendered/*.conf 2>/dev/null | sha_stream
      } | sha_stream
      ;;
    verify) { env_ports_digest; env_get SALES_MODE; } | sha_stream ;;
  esac
}

# ---------------------------------------------------------------------------
# 快照
# ---------------------------------------------------------------------------

prune_snapshots() {
  local count
  count=$(find "$SNAP_DIR" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)
  if [ "$count" -gt "$KEEP_SNAPSHOTS" ]; then
    find "$SNAP_DIR" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' 2>/dev/null \
      | sort -n | head -n $((count - KEEP_SNAPSHOTS)) | cut -d' ' -f2- \
      | while read -r old; do rm -rf "$old"; logerr "[INFO] 清理旧快照 $(basename "$old")"; done
  fi
}

snapshot_take() { # stage  -> prints snapshot id
  local stage="$1" sid dir
  sid="snap-$(date -u +%Y%m%dT%H%M%S)-${stage}"
  dir="$SNAP_DIR/$sid"
  mkdir -p "$dir/files"
  [ -f "$ENV_FILE" ] && cp "$ENV_FILE" "$dir/files/env.deploy"
  [ -d "$ROOT/deploy/tls" ] && { mkdir -p "$dir/files/tls"; cp "$ROOT"/deploy/tls/* "$dir/files/tls/" 2>/dev/null || true; }
  [ -d "$ROOT/deploy/edge-rendered" ] && { mkdir -p "$dir/files/edge-rendered"; cp "$ROOT"/deploy/edge-rendered/* "$dir/files/edge-rendered/" 2>/dev/null || true; }
  [ -f "$STATE_DIR/port-map.json" ] && cp "$STATE_DIR/port-map.json" "$dir/files/port-map.json"
  : > "$dir/images.txt"
  local name
  for name in "${IMAGES[@]}"; do
    local id; id="$(image_id "$name")"
    [ "$id" != "missing" ] && printf '%s %s\n' "$name" "$id" >> "$dir/images.txt"
  done
  {
    printf 'snapshot=%s\n' "$sid"
    printf 'stage=%s\n' "$stage"
    printf 'created_at=%s\n' "$(date -u +%FT%TZ)"
    printf 'git_commit=%s\n' "$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
    printf 'sales_mode=%s\n' "${SALES_MODE:-}"
  } > "$dir/meta.txt"
  if [ "$SNAPSHOT_DATA" = "1" ] && [ -f "$ENV_FILE" ] && compose ps postgres 2>/dev/null | grep -q "Up"; then
    logerr "[INFO] 快照包含数据备份（db.dump + data.tar.gz）"
    if BACKUP_ROOT="$dir/data" bash "$ROOT/scripts/backup.sh" >/dev/null 2>&1; then
      logerr "[PASS] 数据备份完成"
    else
      warn "数据备份失败：快照只含配置与镜像 tag"
      rm -rf "$dir/data"
    fi
  fi
  ( cd "$dir" && find files images.txt meta.txt -type f 2>/dev/null | sort | xargs sha256sum > SHA256SUMS )
  prune_snapshots
  printf '%s' "$sid"
}

restore_snapshot_files() {
  local dir="$1"
  [ -f "$dir/files/env.deploy" ] && { cp "$dir/files/env.deploy" "$ENV_FILE"; chmod 600 "$ENV_FILE"; }
  if [ -d "$dir/files/tls" ]; then mkdir -p "$ROOT/deploy/tls"; cp -f "$dir"/files/tls/* "$ROOT/deploy/tls/"; fi
  if [ -d "$dir/files/edge-rendered" ]; then
    mkdir -p "$ROOT/deploy/edge-rendered"; rm -f "$ROOT"/deploy/edge-rendered/*.conf 2>/dev/null || true
    cp -f "$dir"/files/edge-rendered/* "$ROOT/deploy/edge-rendered/" 2>/dev/null || true
  fi
  [ -f "$dir/files/port-map.json" ] && cp "$dir/files/port-map.json" "$STATE_DIR/port-map.json"
  local line name id
  while read -r name id; do
    [ -z "$name" ] && continue
    if docker image inspect "$id" >/dev/null 2>&1; then docker tag "$id" "$name"; fi
  done < "$dir/images.txt"
}

restore_snapshot_data() {
  local dir="$1"
  local src
  src="$(find "$dir/data" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | sort | tail -1)"
  [ -n "$src" ] && [ -f "$src/db.dump" ] || { warn "快照没有可用数据备份，跳过数据恢复"; return 0; }
  compose up -d postgres
  local i
  for i in $(seq 1 60); do
    compose exec -T postgres pg_isready -U "$(env_get POSTGRES_USER)" -d "$(env_get POSTGRES_DB)" >/dev/null 2>&1 && break
    sleep 2
  done
  compose exec -T postgres psql -U "$(env_get POSTGRES_USER)" -d "$(env_get POSTGRES_DB)" -q -c \
    "drop schema public cascade; create schema public;" >/dev/null
  compose exec -T postgres psql -U "$(env_get POSTGRES_USER)" -d "$(env_get POSTGRES_DB)" -q -c \
    "create extension if not exists vector; create extension if not exists pgcrypto;" >/dev/null
  compose exec -T postgres pg_restore -U "$(env_get POSTGRES_USER)" -d "$(env_get POSTGRES_DB)" --no-owner --exit-on-error < "$src/db.dump"
  log "[PASS] 数据库已从快照恢复：$src/db.dump"
}

# ---------------------------------------------------------------------------
# 阶段 1：预检
# ---------------------------------------------------------------------------

stage_preflight() {
  log "== 1/6 预检 =="
  local os_family_now
  os_family_now="$(host_profile_core | sed -n 's/^os_family=//p')"
  if ! command -v docker >/dev/null 2>&1; then
    docker_install_guidance "${os_family_now:-linux}"
    die "未找到 docker" 3
  fi
  if ! docker info >/dev/null 2>&1; then
    warn "docker info 失败：守护进程未启动，或当前用户不在 docker 组"
    docker_install_guidance "${os_family_now:-linux}"
    die "Docker 守护进程不可用" 3
  fi
  if ! docker compose version >/dev/null 2>&1; then
    docker_install_guidance "${os_family_now:-linux}"
    die "缺少 docker compose v2 插件" 3
  fi
  command -v openssl >/dev/null 2>&1 || die "缺少 openssl（生成密钥与自签证书需要）" 3
  command -v curl >/dev/null 2>&1 || die "缺少 curl（就绪探测需要）" 3

  # 行尾守卫。Windows 工作区经 core.autocrlf 会写成 CRLF，而在 Linux 上：
  #   - .sh 报 `syntax error near '${\r'`（错误指向函数体，看着像语法写错）
  #   - Dockerfile 的 RUN 续行与 sh -c 命令同样会带上 \r
  # 预检阶段就地归一化，避免把它带进镜像，也避免排查方向被带偏。
  local crlf_files="" f_eol fixed_eol=0
  crlf_files="$(grep -rlU $'\r' "$ROOT/scripts" "$ROOT/deploy" \
      --include='*.sh' --include='*.yml' --include='*.conf' --include='*.template' \
      --include='Dockerfile' --include='*.Dockerfile' 2>/dev/null || true)"
  if [ -n "$crlf_files" ]; then
    warn "检测到 CRLF 行尾（Linux 上会直接语法错误）：$(printf '%s\n' "$crlf_files" | wc -l | tr -d ' ') 个文件"
    while IFS= read -r f_eol; do
      [ -n "$f_eol" ] || continue
      if [ -w "$f_eol" ] && sed -i 's/\r$//' "$f_eol" 2>/dev/null; then
        fixed_eol=$((fixed_eol + 1))
      else
        die "无法归一化行尾：$f_eol（在可写副本上运行 bash scripts/fix_eol.sh 后重试）" 3
      fi
    done <<< "$crlf_files"
    log "[FIX] 已归一化 ${fixed_eol} 个文件的行尾（CRLF→LF）"
  fi

  local mem_mb disk_gb
  mem_mb=$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)
  disk_gb=$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2 {printf "%d", $4/1024/1024}' || echo 0)
  [ "${mem_mb:-0}" -lt 3800 ] && warn "内存 ${mem_mb}MB 低于建议的 4GB，构建前端镜像可能 OOM"
  [ "${disk_gb:-0}" -lt 10 ] && warn "可用磁盘 ${disk_gb}GB 低于建议的 10GB"

  if [ ! -f "$ENV_FILE" ]; then
    local server_name operator_email owner_email sales_mode
    local web_port ops_port tls_port tls_ops_port redirect_port mock_port defaults
    server_name="${SERVER_NAME:-localhost}"
    operator_email="$(mail_for ops "$server_name")"
    owner_email="$(mail_for admin "$server_name")"
    sales_mode="${MODE_FLAG:-${SALES_MODE:-private}}"
    defaults="WEB_PORT=${WEB_PORT:-3000} OPS_PORT=${OPS_PORT:-3001} TLS_PORT=${TLS_PORT:-8443} TLS_OPS_PORT=${TLS_OPS_PORT:-8444} HTTP_REDIRECT_PORT=${HTTP_REDIRECT_PORT:-8088} MOCK_LLM_PORT=${MOCK_LLM_PORT:-18101}"
    web_port="$(pick_port "${WEB_PORT:-3000}" WEB_PORT)"
    ops_port="$(pick_port "${OPS_PORT:-3001}" OPS_PORT)"
    tls_port="$(pick_port "${TLS_PORT:-8443}" TLS_PORT)"
    tls_ops_port="$(pick_port "${TLS_OPS_PORT:-8444}" TLS_OPS_PORT)"
    redirect_port="$(pick_port "${HTTP_REDIRECT_PORT:-8088}" HTTP_REDIRECT_PORT)"
    mock_port="$(pick_port "${MOCK_LLM_PORT:-18101}" MOCK_LLM_PORT)"
    cat > "$ENV_FILE" <<EOF
# 由 scripts/deploy_engine.sh 生成于 $(date '+%Y-%m-%d %H:%M:%S')。
# 含真实密钥：权限 600，已在 .gitignore 中，禁止提交或粘贴到聊天。
POSTGRES_USER=ruopu
POSTGRES_DB=ruopu
POSTGRES_PASSWORD=$(rand 24)
RUOPU_APP_PASSWORD=$(rand 24)
RUOPU_APP_ROLE=ruopu_app
INTERNAL_SERVICE_TOKEN=$(rand 32)
JWT_SECRET=$(rand 48)

SERVER_NAME=${server_name}
TLS_PORT=${tls_port}
TLS_OPS_PORT=${tls_ops_port}
HTTP_REDIRECT_PORT=${redirect_port}
WEB_PORT=${web_port}
OPS_PORT=${ops_port}
MOCK_LLM_PORT=${mock_port}
CORS_ORIGINS=https://${server_name}:${tls_port},http://localhost:${web_port},http://127.0.0.1:${web_port}

PIP_INDEX=${PIP_INDEX:-https://pypi.tuna.tsinghua.edu.cn/simple}
NPM_REGISTRY=${NPM_REGISTRY:-https://registry.npmmirror.com}
RUNTIME_MAX_TENANTS=8
TENANT_MAX_CONCURRENCY=2
TURN_TIMEOUT_MS=90000
TURN_MAX_OUTPUT_BYTES=4194304
LOG_LEVEL=INFO
SALES_MODE=${sales_mode}
APP_ENV=production
ALLOW_STUB=${ALLOW_STUB_FLAG:-0}
EOF
    if [ "$sales_mode" = "saas" ]; then
      {
        printf 'PLATFORM_OPERATOR_EMAIL=%s\n' "$operator_email"
        printf 'PLATFORM_OPERATOR_PASSWORD=%s\n' "$(rand 16)"
      } >> "$ENV_FILE"
    else
      {
        printf 'PRIVATE_OWNER_EMAIL=%s\n' "$owner_email"
        printf 'PRIVATE_OWNER_PASSWORD=%s\n' "$(rand 12)"
        printf 'PRIVATE_TEAM_NAME=%s\n' "${TEAM_NAME:-Ruopu}"
      } >> "$ENV_FILE"
    fi
    local key value
    for key in LLM_BASE_URL LLM_API_KEY LLM_MODEL LLM_EMBEDDING_MODEL EMBEDDING_DIM; do
      value="${!key:-}"
      if [ -z "$value" ] && [ -f "$ROOT/.env" ]; then value="$(env_get_file "$ROOT/.env" "$key")"; fi
      if [ -n "$value" ]; then printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"; fi
    done
    chmod 600 "$ENV_FILE"
    mkdir -p "$ROOT/deploy/secrets"
    if [ "$sales_mode" = "saas" ]; then
      printf '%s\n' "$(env_get PLATFORM_OPERATOR_PASSWORD)" > "$ROOT/deploy/secrets/ops_password.txt"
      chmod 600 "$ROOT/deploy/secrets/ops_password.txt" 2>/dev/null || true
    else
      printf '%s\n' "$(env_get PRIVATE_OWNER_PASSWORD)" > "$ROOT/deploy/secrets/owner_password.txt"
      chmod 600 "$ROOT/deploy/secrets/owner_password.txt" 2>/dev/null || true
    fi
    log "[PASS] 已生成 .env.deploy（权限 600），形态=${sales_mode}"
    printf '%s\n' "$defaults" > "$STATE_DIR/env-defaults.txt"
    {
      printf '{\n'
      printf '  "WEB_PORT": %s,\n' "$web_port"
      printf '  "OPS_PORT": %s,\n' "$ops_port"
      printf '  "TLS_PORT": %s,\n' "$tls_port"
      printf '  "TLS_OPS_PORT": %s,\n' "$tls_ops_port"
      printf '  "HTTP_REDIRECT_PORT": %s,\n' "$redirect_port"
      printf '  "MOCK_LLM_PORT": %s,\n' "$mock_port"
      printf '  "decisions": "端口占用自动避让；非 root 不使用 1024 以下端口"\n'
      printf '}\n'
    } > "$STATE_DIR/port-map.json"
  else
    local existing
    existing="$(env_get SALES_MODE)"; [ -z "$existing" ] && existing="saas"
    if [ -n "$MODE_FLAG" ] && [ "$MODE_FLAG" != "$existing" ]; then
      warn "形态从 ${existing} 改为 ${MODE_FLAG}：组件集合会变，已有数据的部署通常需要新库"
      set_env SALES_MODE "$MODE_FLAG"; existing="$MODE_FLAG"
      if [ "$existing" = "private" ] && [ -z "$(env_get PRIVATE_OWNER_EMAIL)" ]; then
        {
          printf 'PRIVATE_OWNER_EMAIL=%s\n' "$(mail_for admin "$(env_get SERVER_NAME)")"
          printf 'PRIVATE_OWNER_PASSWORD=%s\n' "$(rand 12)"
          printf 'PRIVATE_TEAM_NAME=%s\n' "${TEAM_NAME:-Ruopu}"
        } >> "$ENV_FILE"
        mkdir -p "$ROOT/deploy/secrets"
        printf '%s\n' "$(env_get PRIVATE_OWNER_PASSWORD)" > "$ROOT/deploy/secrets/owner_password.txt"
        chmod 600 "$ROOT/deploy/secrets/owner_password.txt" 2>/dev/null || true
      fi
      if [ "$existing" = "saas" ] && [ -z "$(env_get PLATFORM_OPERATOR_EMAIL)" ]; then
        {
          printf 'PLATFORM_OPERATOR_EMAIL=%s\n' "$(mail_for ops "$(env_get SERVER_NAME)")"
          printf 'PLATFORM_OPERATOR_PASSWORD=%s\n' "$(rand 16)"
        } >> "$ENV_FILE"
        mkdir -p "$ROOT/deploy/secrets"
        printf '%s\n' "$(env_get PLATFORM_OPERATOR_PASSWORD)" > "$ROOT/deploy/secrets/ops_password.txt"
        chmod 600 "$ROOT/deploy/secrets/ops_password.txt" 2>/dev/null || true
      fi
    fi
    # 桩开关每次都要显式落值（默认 0）。只在传了 --allow-stub 时写，
    # 会让一次演练留下的 ALLOW_STUB=1 永久生效：之后看着是正式安装，
    # 实际对话仍在走桩，而冒烟只记 SKIP，没人会发现。
    set_env ALLOW_STUB "$ALLOW_STUB"
    log "[PASS] 复用已有 .env.deploy，形态=${existing}"
  fi

  # 网络地址池探测：历史上被悬空网络占满时，报错看着像编排写错。
  if ! docker network create ruopu-net-probe >/dev/null 2>&1; then
    warn "无法创建网络（地址池可能被占满），清理悬空网络后重试"
    docker network prune -f >/dev/null 2>&1 || true
    docker network create ruopu-net-probe >/dev/null 2>&1 || die "清理后仍无法创建网络：检查 docker network ls 与 default-address-pools" 3
  fi
  docker network rm ruopu-net-probe >/dev/null 2>&1 || true

  ensure_ports
  proxy_setup
  if [ "${FDE_SPLIT_MODE:-0}" = "1" ]; then
    set_env POSTGRES_REMOTE_HOST "$POSTGRES_REMOTE_HOST"
    set_env POSTGRES_REMOTE_PORT "$POSTGRES_REMOTE_PORT"
    log "[PASS] 双机形态：数据节点 ${POSTGRES_REMOTE_HOST}:${POSTGRES_REMOTE_PORT}（应用节点不跑 postgres）"
  fi

  bash "$ROOT/scripts/deploy_preflight.sh" "$ENV_FILE" --skip-certs
  host_profile_core > "$STATE_DIR/host-profile.txt"
  host_profile_json > "$STATE_DIR/host-profile.json"
  host_profile_write_json
  log "[PASS] 目标机画像：$(grep -E '^(os_family|cgroup|root|docker|mode)=' "$STATE_DIR/host-profile.txt" | tr '\n' ' ')"
  log "[PASS] 预检通过"
}

# ---------------------------------------------------------------------------
# 阶段 2：制品就绪
# ---------------------------------------------------------------------------

stage_artifacts() {
  log "== 2/6 制品就绪 =="
  if [ "$OFFLINE" = "1" ] && [ -n "${RUOPU_OFFLINE_BUNDLE:-}" ]; then
    local bundle="$RUOPU_OFFLINE_BUNDLE"
    [ -f "$bundle/SHA256SUMS" ] || die "离线包缺少 SHA256SUMS：$bundle" 5
    ( cd "$bundle" && sha256sum -c SHA256SUMS --quiet ) || die "离线包校验失败，已停止部署" 5
    log "[PASS] 离线包校验通过"
  fi

  if [ "$SKIP_BUILD" -eq 1 ]; then
    local missing=() name
    for name in "${IMAGES[@]}"; do
      docker image inspect "$name" >/dev/null 2>&1 || missing+=("$name")
    done
    if [ "${#missing[@]}" -gt 0 ]; then
      die "跳过构建但缺少镜像：${missing[*]}；先在线构建或使用完整离线包" 3
    fi
    log "[PASS] 5 个镜像已就绪"
    return 0
  fi

  if [ -d "$ROOT/vendor/wheels" ] && [ "$(ls -1 "$ROOT/vendor/wheels" | wc -l)" -gt 20 ]; then
    log "[INFO] 使用离线 wheelhouse 构建后端镜像（vendor/wheels）"
    local proxy_args=()
    if [ -n "$(env_get HTTP_PROXY)" ]; then
      # BuildKit 的预定义代理参数：不需要 Dockerfile 里写 ARG 也会生效。
      proxy_args=(--build-arg "HTTP_PROXY=$(env_get HTTP_PROXY)"
                  --build-arg "HTTPS_PROXY=$(env_get HTTPS_PROXY)"
                  --build-arg "NO_PROXY=$(env_get NO_PROXY)")
    fi
    docker build -f "$ROOT/deploy/docker/backend.offline.Dockerfile" \
      "${proxy_args[@]}" -t ruopu-backend:latest -t ruopu-migrate:latest "$ROOT"
  else
    COMPOSE_PARALLEL_LIMIT=1 compose build backend migrate
  fi

  local svc attempt
  build_front() {
    svc="$1"
    attempt=1
    while [ "$attempt" -le 3 ]; do
      COMPOSE_PARALLEL_LIMIT=1 compose --profile ops build "$svc" && return 0
      warn "${svc} 第 ${attempt} 次构建失败（多为 npm 读超时），重试"
      attempt=$((attempt + 1)); sleep 5
    done
    die "${svc} 连续 3 次构建失败；先手工执行 docker compose build ${svc} 观察具体包" 4
  }
  build_front web
  [ "$(env_get SALES_MODE)" = "saas" ] && build_front ops-web

  if [ "$SKIP_RUNTIME_BUILD" -eq 1 ] && docker image inspect ruopu-agent-runtime:latest >/dev/null 2>&1; then
    log "[INFO] 跳过运行时构建（已存在 ruopu-agent-runtime:latest）"
  elif ! COMPOSE_PARALLEL_LIMIT=1 compose build agent-runtime; then
    if [ -d "$ROOT/agent-runtime/node_modules" ]; then
      warn "运行时镜像 npm ci 失败，改用仓库内 node_modules 离线构建"
      bash "$ROOT/scripts/build_runtime_offline.sh" || die "运行时离线构建也失败" 4
    else
      die "运行时镜像构建失败，且没有可用的 node_modules 兜底" 4
    fi
  fi
  log "[PASS] 镜像构建完成"
}

# ---------------------------------------------------------------------------
# 阶段 3：数据层
# ---------------------------------------------------------------------------

stage_data() {
  log "== 3/6 数据层 =="
  local pg_user pg_db i
  pg_user="$(env_get POSTGRES_USER)"; pg_db="$(env_get POSTGRES_DB)"
  local psql_base=(docker run --rm -i -e "PGPASSWORD=$(env_get POSTGRES_PASSWORD)")
  if [ "${FDE_SPLIT_MODE:-0}" = "1" ]; then
    local rhost rport
    rhost="$(env_get POSTGRES_REMOTE_HOST)"; rport="$(env_get POSTGRES_REMOTE_PORT)"; rport="${rport:-5432}"
    [ -n "$rhost" ] || die "双机形态缺少 POSTGRES_REMOTE_HOST（用 --data-host 指定）" 3
    log "[INFO] 双机形态：数据节点 ${rhost}:${rport}，应用节点不启动本地 postgres"
    "${psql_base[@]}" pgvector/pgvector:pg16 \
      pg_isready -h "$rhost" -p "$rport" -U "$pg_user" -d "$pg_db" >/dev/null 2>&1 \
      || die "数据节点 ${rhost}:${rport} 不可达或数据库未就绪；先在数据节点按 docker-compose.data-node.yml 起库" 3
    log "[PASS] 数据节点可达"
  else
    compose up -d postgres
    for i in $(seq 1 60); do
      compose exec -T postgres pg_isready -U "$pg_user" -d "$pg_db" >/dev/null 2>&1 && break
      [ "$i" = "60" ] && die "PostgreSQL 60 次探测仍未就绪" 4
      sleep 2
    done
    log "[PASS] PostgreSQL 就绪"
  fi

  docker image inspect ruopu-migrate:latest >/dev/null 2>&1 || die "缺少 ruopu-migrate:latest" 3
  compose run --rm migrate
  log "[PASS] 迁移执行完成"

  local app_role rls_tables rls_policies superuser bypass
  app_role="$(env_get RUOPU_APP_ROLE)"; app_role="${app_role:-ruopu_app}"
  local rls_sql="select
         (select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace
            where n.nspname='public' and c.relrowsecurity),
         (select count(*) from pg_policies where schemaname='public'),
         (select rolsuper from pg_roles where rolname='${app_role}'),
         (select rolbypassrls from pg_roles where rolname='${app_role}')"
  if [ "${FDE_SPLIT_MODE:-0}" = "1" ]; then
    read -r rls_tables rls_policies superuser bypass < <(
      "${psql_base[@]}" pgvector/pgvector:pg16 psql \
        -h "$(env_get POSTGRES_REMOTE_HOST)" -p "$(env_get POSTGRES_REMOTE_PORT)" \
        -U "$pg_user" -d "$pg_db" -tA -F' ' -c "$rls_sql"
    )
  else
    read -r rls_tables rls_policies superuser bypass < <(
      compose exec -T postgres psql -U "$pg_user" -d "$pg_db" -tA -F' ' -c "$rls_sql"
    )
  fi
  log "[INFO] 启用 RLS 表=${rls_tables:-?} 策略=${rls_policies:-?} 角色 super=${superuser:-?} bypassrls=${bypass:-?}"
  { [ "${rls_policies:-0}" -gt 0 ] && [ "${superuser:-t}" = "f" ] && [ "${bypass:-t}" = "f" ]; } \
    || die "行级安全未按预期生效（策略=${rls_policies:-0} super=${superuser:-?} bypassrls=${bypass:-?}）" 4
  log "[PASS] RLS 生效且应用角色无超级权限"
}

# ---------------------------------------------------------------------------
# 阶段 4：应用层
# ---------------------------------------------------------------------------

stage_app() {
  log "== 4/6 应用层 =="
  local mode web_port i web_ok=000 api_ok=000
  mode="$(env_get SALES_MODE)"; web_port="$(env_get WEB_PORT)"
  if [ "$mode" = "saas" ]; then
    compose --profile ops up -d backend agent-runtime
    # web / ops-web 的 nginx 在启动时把 backend 主机名解析成 IP 并缓存。
    # backend 重建后容器 IP 会变，不跟着重建就会一直返回 502
    # （现象：web 页面 200、/api/health 502，backend 自身日志却全是 200）。
    compose --profile ops up -d --force-recreate --no-deps web ops-web
  else
    compose --profile ops rm -sf ops-web >/dev/null 2>&1 || true
    compose up -d backend agent-runtime
    compose up -d --force-recreate --no-deps web
  fi
  for i in $(seq 1 60); do
    web_ok=$(curl -fsS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${web_port}/healthz" 2>/dev/null || echo 000)
    api_ok=$(curl -fsS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${web_port}/api/health" 2>/dev/null || echo 000)
    if [ "$web_ok" = "200" ] && [ "$api_ok" = "200" ]; then
      log "[PASS] 应用层就绪（第 ${i} 次探测）"
      return 0
    fi
    sleep 2
  done
  compose ps
  compose logs --tail=60 backend agent-runtime | tail -60 || true
  die "应用层 120 秒内未就绪（web=${web_ok:-?} api=${api_ok:-?}）" 4
}

# ---------------------------------------------------------------------------
# 阶段 5：入口层
# ---------------------------------------------------------------------------

stage_edge() {
  log "== 5/6 入口层 =="
  local sales_mode server_name tls_port tls_ops_port
  sales_mode="$(env_get SALES_MODE)"; server_name="$(env_get SERVER_NAME)"
  tls_port="$(env_get TLS_PORT)"; tls_ops_port="$(env_get TLS_OPS_PORT)"

  mkdir -p "$ROOT/deploy/tls"
  if [ ! -s "$ROOT/deploy/tls/fullchain.pem" ] || [ ! -s "$ROOT/deploy/tls/privkey.pem" ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
      -keyout "$ROOT/deploy/tls/privkey.pem" \
      -out "$ROOT/deploy/tls/fullchain.pem" \
      -subj "/CN=${server_name}" \
      -addext "subjectAltName=DNS:${server_name},DNS:localhost,IP:127.0.0.1" >/dev/null 2>&1
    chmod 600 "$ROOT/deploy/tls/privkey.pem"
    log "[PASS] 已生成自签证书（CN=${server_name}）；生产请替换为正式证书"
  else
    log "[PASS] 复用已有证书"
  fi

  local render="$ROOT/deploy/edge-rendered"
  mkdir -p "$render"; rm -f "$render"/*.conf 2>/dev/null || true
  sed -e "s|__SERVER_NAME__|${server_name}|g" -e "s|__TLS_PORT__|${tls_port}|g" \
    "$ROOT/deploy/docker/edge-main.conf.template" > "$render/default.conf"
  if [ "$sales_mode" = "saas" ]; then
    sed -e "s|__SERVER_NAME__|${server_name}|g" -e "s|__TLS_OPS_PORT__|${tls_ops_port}|g" \
      "$ROOT/deploy/docker/edge-ops.conf.template" > "$render/ops.conf"
    log "[PASS] 入口已渲染：租户端 + 运营台"
  else
    log "[PASS] 入口已渲染：仅租户端（私有化不交付运营台）"
  fi

  bash "$ROOT/scripts/deploy_preflight.sh" "$ENV_FILE"
  # 必须强制重建 edge：nginx 在启动时把 upstream 主机名解析成 IP 并缓存，
  # 应用层重建后容器 IP 会变，不重建 edge 就会一直 502（连的是已经不存在的地址）。
  compose up -d --force-recreate edge

  local i tls_ok
  for i in $(seq 1 45); do
    tls_ok=$(curl -kfsS -o /dev/null -w '%{http_code}' "https://127.0.0.1:${tls_port}/api/health" 2>/dev/null || echo 000)
    [ "$tls_ok" = "200" ] && { log "[PASS] 入口就绪（第 ${i} 次探测）"; return 0; }
    sleep 2
  done
  compose logs --tail=40 edge || true
  die "入口 90 秒内未就绪（tls=${tls_ok:-?}）" 4
}

# ---------------------------------------------------------------------------
# 阶段 6：验证
# ---------------------------------------------------------------------------

have_python3() {
  # 离线客户机上常有"能找到但跑不起来"的 python3（缺库/软链断），
  # 也常有运维要求统一在容器里跑脚本的情况。FDE_FORCE_NO_PYTHON=1 强制走容器回退分支。
  [ "${FDE_FORCE_NO_PYTHON:-0}" = "1" ] && return 1
  command -v python3 >/dev/null 2>&1
}

stage_verify() {
  log "== 6/6 验证 =="
  local sales_mode web_port ops_port tls_port i ready=0
  sales_mode="$(env_get SALES_MODE)"; web_port="$(env_get WEB_PORT)"
  ops_port="$(env_get OPS_PORT)"; tls_port="$(env_get TLS_PORT)"
  local web_ok api_ok tls_ok ops_ok
  for i in $(seq 1 90); do
    web_ok=$(curl -fsS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${web_port}/healthz" 2>/dev/null || echo 000)
    api_ok=$(curl -fsS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${web_port}/api/health" 2>/dev/null || echo 000)
    tls_ok=$(curl -kfsS -o /dev/null -w '%{http_code}' "https://127.0.0.1:${tls_port}/api/health" 2>/dev/null || echo 000)
    ops_ok="n/a"
    if [ "$sales_mode" = "saas" ]; then
      ops_ok=$(curl -fsS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${ops_port}/healthz" 2>/dev/null || echo 000)
    fi
    if [ "$web_ok" = "200" ] && [ "$api_ok" = "200" ] && [ "$tls_ok" = "200" ] && { [ "$ops_ok" = "200" ] || [ "$ops_ok" = "n/a" ]; }; then
      ready=1
      log "[PASS] 就绪（第 ${i} 次探测）：web=${web_ok} api=${api_ok} tls=${tls_ok} ops=${ops_ok}"
      break
    fi
    sleep 2
  done
  [ "$ready" -eq 1 ] || { compose ps; compose logs --tail=60 backend migrate agent-runtime || true; die "180 秒内未就绪：web=${web_ok} api=${api_ok} tls=${tls_ok} ops=${ops_ok}" 4; }

  if [ "$sales_mode" = "private" ]; then
    local owner_email owner_pw team
    owner_email="$(env_get PRIVATE_OWNER_EMAIL)"; owner_pw="$(env_get PRIVATE_OWNER_PASSWORD)"; team="$(env_get PRIVATE_TEAM_NAME)"
    if have_python3; then
      BOOTSTRAP_API="http://127.0.0.1:${web_port}/api" \
      OWNER_EMAIL="$owner_email" OWNER_PASSWORD="$owner_pw" OWNER_TEAM_NAME="$team" \
        python3 "$ROOT/scripts/bootstrap_owner.py"
    else
      # 镜像里只有 deploy_smoke.py，没有 bootstrap_owner.py；
      # 回退路径要先把脚本拷进容器，否则 python 会报 No such file。
      compose cp "$ROOT/scripts/bootstrap_owner.py" backend:/tmp/bootstrap_owner.py >/dev/null 2>&1 || true
      compose exec -T \
        -e BOOTSTRAP_API="http://127.0.0.1:8080/api" \
        -e OWNER_EMAIL="$owner_email" -e OWNER_PASSWORD="$owner_pw" -e OWNER_TEAM_NAME="$team" \
        backend sh -c 'if [ -f /tmp/bootstrap_owner.py ]; then python /tmp/bootstrap_owner.py; else python /app/scripts/bootstrap_owner.py; fi'
    fi
  fi

  # 冒烟里"对话是否必须走真实模型"取决于有没有可用模型端点。
  # --allow-stub 的语义就是"先装起来、对话走桩、不算交付证据"，
  # 所以桩模式下必须按 SKIP 处理，否则桩安装永远过不了验证。
  #
  # 注意：不能只看 .env.deploy 里的 ALLOW_STUB。该值由预检阶段写入，而
  # --resume / --from 会跳过预检，此时命令行传了 --allow-stub 却读不到，
  # 结果把"允许桩"当成"必须真实模型"，一次桩安装被判失败。
  local smoke_expect_live=1
  local allow_stub_now; allow_stub_now="$(env_get ALLOW_STUB)"
  [ -n "$ALLOW_STUB_FLAG" ] && allow_stub_now="$ALLOW_STUB_FLAG"
  if [ -z "$(env_get LLM_BASE_URL)" ]; then
    smoke_expect_live=0
    log "[INFO] 未配置 LLM_BASE_URL：对话走桩，真实模型验收记 SKIP"
  elif [ "$allow_stub_now" = "1" ]; then
    smoke_expect_live=0
    log "[INFO] ALLOW_STUB=1：跳过真实模型验收（对话一项记 SKIP，不算交付证据）"
  fi
  local smoke_rc=0
  if have_python3; then
    SMOKE_API="http://127.0.0.1:${web_port}/api" \
    SMOKE_TLS_API="https://127.0.0.1:${tls_port}/api" \
    SMOKE_OPS_API="http://127.0.0.1:${ops_port}/api" \
    SMOKE_SALES_MODE="$sales_mode" \
    SMOKE_OWNER_EMAIL="$(env_get PRIVATE_OWNER_EMAIL)" \
    SMOKE_OWNER_PASSWORD="$(env_get PRIVATE_OWNER_PASSWORD)" \
    SMOKE_OPERATOR_EMAIL="$(env_get PLATFORM_OPERATOR_EMAIL)" \
    SMOKE_OPERATOR_PASSWORD="$(env_get PLATFORM_OPERATOR_PASSWORD)" \
    SMOKE_EXPECT_LIVE="$smoke_expect_live" \
      python3 "$ROOT/scripts/deploy_smoke.py" || smoke_rc=$?
  else
    compose exec -T \
      -e SMOKE_API="http://web/api" \
      -e SMOKE_TLS_API="https://edge/api" \
      -e SMOKE_OPS_API="http://ops-web/api" \
      -e SMOKE_SALES_MODE="$sales_mode" \
      -e SMOKE_OWNER_EMAIL="$(env_get PRIVATE_OWNER_EMAIL)" \
      -e SMOKE_OWNER_PASSWORD="$(env_get PRIVATE_OWNER_PASSWORD)" \
      -e SMOKE_OPERATOR_EMAIL="$(env_get PLATFORM_OPERATOR_EMAIL)" \
      -e SMOKE_OPERATOR_PASSWORD="$(env_get PLATFORM_OPERATOR_PASSWORD)" \
      -e SMOKE_EXPECT_LIVE="$smoke_expect_live" \
      backend python /app/scripts/deploy_smoke.py || smoke_rc=$?
  fi
  # 冒烟自己会打明细，这里只把"有没有过"变成阶段结论，别让 FAIL 静默变 PASS。
  if [ "$smoke_rc" -ne 0 ]; then
    die "端到端验收未通过（冒烟退出码 ${smoke_rc}）；明细见上方冒烟输出" 4
  fi
  log "[PASS] 端到端验收通过"
}

# ---------------------------------------------------------------------------
# 部署报告
# ---------------------------------------------------------------------------

write_report() {
  local status="$1" report_md="$RUN_DIR/report.md" report_json="$RUN_DIR/report.json"
  local mode web_port version
  mode="$(env_get SALES_MODE 2>/dev/null || echo unknown)"
  web_port="$(env_get WEB_PORT 2>/dev/null || echo unknown)"
  version="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  {
    printf '# Ruopu 部署报告\n\n'
    printf -- '- 运行：%s（%s）\n' "$RUN_ID" "$RUN_KIND"
    printf -- '- 结果：%s\n' "$status"
    printf -- '- 形态：%s；入口：http://127.0.0.1:%s/\n' "$mode" "$web_port"
    printf -- '- 版本：%s\n' "$version"
    printf -- '- 开始：%s\n\n' "$STARTED_AT"
    printf '## 阶段\n\n| 阶段 | 状态 | 耗时(ms) | 退出码 | 指纹 |\n| --- | --- | --- | --- | --- |\n'
    if [ -f "$JOURNAL" ]; then
      sed -n 's/.*"stage":"\([^"]*\)".*"status":"\([^"]*\)".*"exit_code":\([0-9]*\).*"duration_ms":\([0-9]*\).*"fingerprint":"\([^"]*\)".*/\1|\2|\4|\3|\5/p' "$JOURNAL" \
        | while IFS='|' read -r st su du ex fp; do printf '| %s | %s | %s | %s | %s |\n' "$st" "$su" "$du" "$ex" "${fp:0:12}"; done
    fi
    printf '\n## 目标机\n\n```\n'
    [ -f "$STATE_DIR/host-profile.txt" ] && cat "$STATE_DIR/host-profile.txt"
    printf '```\n\n## 端口\n\n```json\n'
    [ -f "$STATE_DIR/port-map.json" ] && cat "$STATE_DIR/port-map.json"
    printf '```\n'
    if [ -n "$FAILED_STAGE" ]; then
      printf '\n## 失败处置\n\n- 失败阶段：%s\n- 先看：fde/state/runs/%s/logs/%s.log\n- 续跑：bash scripts/deploy_up.sh --resume\n- 回滚：bash scripts/deploy_up.sh --rollback latest\n' "$FAILED_STAGE" "$RUN_ID" "$FAILED_STAGE"
      if [ -n "$ROLLBACK_RESULT" ]; then
        printf -- '- 自动回滚：%s\n' "$ROLLBACK_RESULT"
      fi
    fi
  } > "$report_md"
  {
    printf '{"run_id":"%s","kind":"%s","status":"%s","mode":"%s","started_at":"%s","failed_stage":"%s","journal":"%s"}\n' \
      "$RUN_ID" "$RUN_KIND" "$status" "$mode" "$STARTED_AT" "$(jesc "$FAILED_STAGE")" "$JOURNAL"
  } > "$report_json"
  cp "$report_md" "$REPORT_DIR/$RUN_ID-report.md"
  log "[INFO] 部署报告：$report_md"
}

# ---------------------------------------------------------------------------
# 计划
# ---------------------------------------------------------------------------

print_plan() {
  local stage fp last status prev_fp
  if [ "$JSON_OUT" = "1" ]; then
    printf '{"repo":"%s","env_file":"%s","mode":"%s","stages":[' \
      "$(jesc "$ROOT")" "$(jesc "$ENV_FILE")" "$(jesc "${MODE_FLAG:-$(env_get SALES_MODE 2>/dev/null || echo private)}")"
    local first=1
    for stage in "${STAGES[@]}"; do
      fp="$(fp_stage "$stage" 2>/dev/null || echo unavailable)"
      last="$(state_get "$stage")"; status="${last%%|*}"; prev_fp="${last#*|}"
      [ "$first" = "1" ] || printf ','
      first=0
      printf '{"stage":"%s","title":"%s","preconditions":"%s","artifacts":"%s","fingerprint":"%s","last_status":"%s","will_skip":"%s"}' \
        "$stage" "$(stage_title "$stage")" "$(jesc "$(stage_preconditions "$stage")")" \
        "$(jesc "$(stage_artifacts_list "$stage")")" "$fp" "${status:-none}" \
        "$([ "$status" = "done" ] && [ "$prev_fp" = "$fp" ] && echo yes || echo no)"
    done
    printf ']}\n'
    return 0
  fi
  log "Ruopu 部署计划（形态：${MODE_FLAG:-$(env_get SALES_MODE 2>/dev/null || echo private)}）"
  log ""
  for stage in "${STAGES[@]}"; do
    fp="$(fp_stage "$stage" 2>/dev/null || echo unavailable)"
    last="$(state_get "$stage")"; status="${last%%|*}"; prev_fp="${last#*|}"
    log "[$(( $(stage_index "$stage") + 1 ))/6] $stage（$(stage_title "$stage")）"
    log "      前置：$(stage_preconditions "$stage")"
    log "      产物：$(stage_artifacts_list "$stage")"
    log "      指纹：${fp:0:12}  上次：${status:-无}$([ "$status" = "done" ] && [ "$prev_fp" = "$fp" ] && echo "（指纹未变，resume 会跳过）")"
  done
  log ""
  log "执行：bash scripts/deploy_up.sh            # 全量安装"
  log "续跑：bash scripts/deploy_up.sh --resume   # 从失败阶段继续"
}

# ---------------------------------------------------------------------------
# 回滚
# ---------------------------------------------------------------------------

rollback_run() {
  local target="$1" dir sid
  if [ "$target" = "latest" ]; then
    sid="$(find "$SNAP_DIR" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %f\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2)"
  else
    sid="$target"
  fi
  [ -n "$sid" ] || die "没有可用快照（$SNAP_DIR）" 3
  dir="$SNAP_DIR/$sid"
  [ -d "$dir" ] || die "快照不存在：$sid" 3

  init_run
  RUN_KIND="rollback"
  log "== 回滚到 $sid =="
  ( cd "$dir" && sha256sum -c SHA256SUMS --quiet ) || die "快照校验失败：$sid（文件被改动或损坏）" 5
  log "[PASS] 快照校验通过"

  restore_snapshot_files "$dir"
  log "[PASS] 配置、证书、渲染产物与镜像 tag 已恢复"
  if [ "$ROLLBACK_DATA" = "1" ]; then restore_snapshot_data "$dir"; fi

  local mode; mode="$(env_get SALES_MODE)"
  if [ "$mode" = "saas" ]; then compose --profile ops up -d; else compose up -d; fi

  local started code fp
  fp="$(fp_stage verify)"
  started="$(now_ms)"
  set +e
  ( set -Eeuo pipefail; stage_verify ) 2>&1 | tee "$LOG_DIR/verify.log"
  code=${PIPESTATUS[0]}
  set -e
  journal_append verify "$([ "$code" -eq 0 ] && echo succeeded || echo failed)" "$code" "$(( $(now_ms) - started ))" "$fp" "$(sha_of "$LOG_DIR/verify.log")" "回滚后验证失败"
  if [ "$code" -ne 0 ]; then
    FAILED_STAGE="verify"
    write_report failed
    die "回滚完成但服务未恢复可用；见 $LOG_DIR/verify.log" 4
  fi
  state_write verify done "$fp"
  write_report succeeded
  log "[PASS] 已回滚到 $sid 且服务验证通过"
}

# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

run_stage() { # stage
  local stage="$1" fp started code last status prev_fp skip_reason
  fp="$(fp_stage "$stage" 2>/dev/null || echo unavailable)"
  last="$(state_get "$stage")"; status="${last%%|*}"; prev_fp="${last#*|}"
  skip_reason=""
  if [ "$RESUME" = "1" ] && [ "$status" = "done" ] && [ "$prev_fp" = "$fp" ]; then
    skip_reason="指纹未变（${fp:0:12}），上次已完成"
  fi
  if [ -n "$skip_reason" ]; then
    log "[SKIP] $(stage_title "$stage")：$skip_reason"
    journal_append "$stage" skipped 0 0 "$fp" "" "$skip_reason"
    event_emit "$stage" skipped 1 0 "$skip_reason"
    return 0
  fi

  local want_snapshot=0
  local item
  for item in "${STAGE_MUTATING[@]}"; do [ "$item" = "$stage" ] && want_snapshot=1; done
  if [ "$want_snapshot" = "1" ] && [ -f "$ENV_FILE" ] && { [ -f "$STATE_DIR/last-run.state" ] || [ -d "$ROOT/deploy/tls" ]; }; then
    local snap
    snap="$(snapshot_take "$stage" | tail -n 1)"
    if [ -d "$SNAP_DIR/$snap" ]; then
      [ -z "$PRE_SNAPSHOT" ] && PRE_SNAPSHOT="$snap"
    else
      # 拿不到可用的快照 ID 时必须显式报出来：升级失败的回滚目标就是它，
      # 一个假的 ID 会让"自动回滚"在真正需要时才发现无处可回。
      warn "阶段快照 ID 不可用（收到：${snap:0:60}），本次失败将无法自动回滚"
    fi
    log "[INFO] 阶段 ${stage} 前快照：$snap"
    event_emit "$stage" started 1 0 "" 
  else
    event_emit "$stage" started 1 0 ""
  fi

  status="$(state_get "$stage")"; status="${status%%|*}"
  local attempt=1
  [ -n "$status" ] && [ "$status" != "done" ] && attempt=2

  # 关键：开跑前先把状态写成 running。否则进程被杀（断电、Ctrl-C、超时）时，
  # 该阶段在 last-run.state 里仍是上一轮的 done，--resume 会按"指纹未变已完成"
  # 跳过它——被中断到一半的阶段就这样被当成做完了。
  state_write "$stage" running "$fp"

  started="$(now_ms)"
  set +e
  ( set -Eeuo pipefail; "stage_${stage}" ) 2>&1 | tee "$LOG_DIR/${stage}.log"
  code=${PIPESTATUS[0]}
  set -e
  local duration digest
  duration=$(( $(now_ms) - started ))
  digest="$(sha_of "$LOG_DIR/${stage}.log")"

  if [ "$code" -eq 0 ]; then
    journal_append "$stage" succeeded 0 "$duration" "$fp" "$digest" ""
    event_emit "$stage" succeeded "$attempt" "$duration" ""
    state_write "$stage" done "$fp"
    log "[PASS] $(stage_title "$stage") 完成（${duration}ms）"
    STAGE_RC=0
    return 0
  fi

  local blocker
  blocker="$(tail -n 3 "$LOG_DIR/${stage}.log" | redact | tr '\n' ' ' | cut -c1-280)"
  journal_append "$stage" failed "$code" "$duration" "$fp" "$digest" "$blocker"
  event_emit "$stage" failed "$attempt" "$duration" "$blocker"
  state_write "$stage" failed "$fp"
  FAILED_STAGE="$stage"
  log "[FAIL] $(stage_title "$stage") 失败（退出码 ${code}）；日志：$LOG_DIR/${stage}.log"
  # 一律 return 0，把真实退出码交给 STAGE_RC：函数内上面那句 `set -e` 已经把
  # errexit 打开了，这里 return 非零会直接终止整个脚本，回滚与失败报告都成空谈。
  STAGE_RC="$code"
  return 0
}

main() {
  mkdir -p "$STATE_DIR"
  if [ "$PLAN_ONLY" = "1" ]; then print_plan; exit 0; fi
  if [ "$PROFILE_ONLY" = "1" ]; then
    host_profile_core > "$STATE_DIR/host-profile.txt"
    host_profile_json > "$STATE_DIR/host-profile.json"
    host_profile_write_json
    log "[PASS] 目标机画像已生成：$STATE_DIR/fde.host.json"
    grep -E '^(os_family|cgroup|root|docker_group|mode|proxy_injected)=' "$STATE_DIR/host-profile.txt" | sed 's/^/  /'
    exit 0
  fi
  if [ -n "$ROLLBACK_ID" ]; then rollback_run "$ROLLBACK_ID"; exit $?; fi

  [ "$UPGRADE" = "1" ] && RUN_KIND="upgrade"
  init_run
  printf 'kind=%s\nmode=%s\nversion_to=%s\n' "$RUN_KIND" "${MODE_FLAG:-$(env_get SALES_MODE 2>/dev/null || echo private)}" "$VERSION_TO" > "$RUN_DIR/meta.txt"

  local start_index=0 stage idx
  if [ -n "$FROM_STAGE" ]; then
    start_index="$(stage_index "$FROM_STAGE")"
  elif [ "$RESUME" = "1" ]; then
    [ -f "$STATE_DIR/last-run.state" ] || die "没有可续跑的运行记录（fde/state/last-run.state 不存在）" 3
    local found=0 last status
    for stage in "${STAGES[@]}"; do
      last="$(state_get "$stage")"; status="${last%%|*}"
      if [ "$status" != "done" ]; then
        start_index="$(stage_index "$stage")"
        found=1
        break
      fi
    done
    if [ "$found" -eq 0 ]; then
      log "[INFO] 没有未完成的阶段：上次运行六段都已经完成，无需续跑"
      log "       要整链重跑用 --from preflight；只想重验用 --from verify"
      exit 0
    fi
    # 中断点之后的阶段即便还留着上一轮的 done 也不能跳：那次运行根本没走到它们，
    # 留着旧结论就是用上一轮的证据给这一轮背书。全部置回 pending，强制重跑。
    local i
    for i in "${!STAGES[@]}"; do
      if [ "$i" -ge "$start_index" ]; then
        state_write "${STAGES[$i]}" pending ""
      fi
    done
    log "[INFO] 续跑起点：${STAGES[$start_index]}（其后阶段一律重跑，不看旧结论）"
  fi

  if [ "$UPGRADE" = "1" ] && [ -f "$ENV_FILE" ] && [ $start_index -lt 1 ]; then
    log "[INFO] 升级前备份数据库与数据卷"
    BACKUP_ROOT="$STATE_DIR/upgrade-backups" bash "$ROOT/scripts/backup.sh" || die "升级前备份失败，已停止" 4
    start_index=1
  fi

  local failed=0
  for idx in "${!STAGES[@]}"; do
    stage="${STAGES[$idx]}"
    if [ "$idx" -lt "$start_index" ]; then
      local fp; fp="$(fp_stage "$stage" 2>/dev/null || echo unavailable)"
      log "[SKIP] $(stage_title "$stage")：起点之前"
      journal_append "$stage" skipped 0 0 "$fp" "" "起点之前，未执行"
      state_write "$stage" done "$fp"
      continue
    fi
    # 不要写成 `if ! run_stage …`：bash 在 if/&& 这类条件上下文里会抑制 errexit，
    # 而且这个"抑制"会传染进阶段子 shell，导致段内裸命令失败（例如冒烟脚本返回 1）
    # 被当成成功——那正是"验收通过了但对话其实是 fallback"的来路。
    # 这里显式取退出码：子 shell 里没有条件上下文，errexit 才真正生效。
    set +e
    run_stage "$stage"
    local rc="${STAGE_RC:-0}"
    set -e
    if [ "$rc" -ne 0 ]; then failed=1; break; fi
  done

  if [ "$failed" -eq 1 ]; then
    if [ "$UPGRADE" = "1" ] && [ -n "$PRE_SNAPSHOT" ]; then
      log "[WARN] 升级失败，自动回滚到 $PRE_SNAPSHOT"
      # 子 shell 隔离：rollback_run 内部用 die 直接 exit，直接调用会连
      # "写失败报告" 一起吞掉；放到子 shell 里，退出码还能被父流程读到。
      if ( rollback_run "$PRE_SNAPSHOT" ); then
        ROLLBACK_RESULT="已回滚到 $PRE_SNAPSHOT，服务通过验证"
      else
        ROLLBACK_RESULT="回滚到 $PRE_SNAPSHOT 后验证未通过，需要人工介入（见本次 run 的 logs/verify.log）"
      fi
    fi
    write_report failed
    exit 4
  fi

  write_report succeeded
  local sales_mode web_port tls_port ops_port
  sales_mode="$(env_get SALES_MODE)"; web_port="$(env_get WEB_PORT)"
  tls_port="$(env_get TLS_PORT)"; ops_port="$(env_get OPS_PORT)"
  log ""
  log "部署完成（形态：${sales_mode}，运行：${RUN_ID}）："
  log "  租户端  http://127.0.0.1:${web_port}/    （HTTPS https://127.0.0.1:${tls_port}/）"
  if [ "$sales_mode" = "saas" ]; then
    log "  运营台  http://127.0.0.1:${ops_port}/    （HTTPS https://127.0.0.1:$(env_get TLS_OPS_PORT)/）"
    log "  运营员  $(env_get PLATFORM_OPERATOR_EMAIL)  口令 deploy/secrets/ops_password.txt"
  else
    log "  管理员  $(env_get PRIVATE_OWNER_EMAIL)  口令 deploy/secrets/owner_password.txt"
  fi
  log "  报告    $RUN_DIR/report.md"
  log "  停止    bash scripts/deploy_down.sh    （加 --purge 连数据卷一起删）"
}

main "$@"
