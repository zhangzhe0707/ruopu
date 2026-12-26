#!/usr/bin/env bash
# 部署前校验：缺密钥、弱密钥、开发默认值一律拦住。
#
# 为什么单独一步而不是交给 Compose：
#   Compose 的 `${VAR:?}` 只能保证「有值」，拦不住把 POSTGRES_PASSWORD 设成 "ruopu"。
#   而「能起」和「起得安全」是两件事，交付前必须把后者也校验掉。
set -uo pipefail

ENV_FILE="${1:?用法: deploy_preflight.sh <env 文件> [--skip-certs]}"
# 部署引擎把「配置校验」拆到了两个时点：预检阶段还没有证书，入口阶段才有。
# 默认行为（不带参数）与旧版完全一致：证书缺失即失败。
SKIP_CERTS=0
[ "${2:-}" = "--skip-certs" ] && SKIP_CERTS=1
fail=0

env_get() {
  # 只按第一处 '=' 切分，值里允许出现 '='、'/'、'+' 等字符
  # 去掉 \r：CRLF 的 .env.deploy 会让「口令长度」多算 1，也会把 \r 带进容器
  sed -n "s/^$1=//p" "$ENV_FILE" | head -1 | tr -d '\r'
}

check_set() {
  local key="$1" min="$2" value
  value="$(env_get "$key")"
  if [ -z "$value" ]; then
    echo "[FAIL] $key 为空"
    fail=1
    return
  fi
  case "$key" in
    POSTGRES_PASSWORD|RUOPU_APP_PASSWORD) ;;
    LLM_API_KEY) return ;;
  esac
  if [ "${#value}" -lt "$min" ]; then
    echo "[FAIL] $key 长度 ${#value} < $min"
    fail=1
    return
  fi
  case "$value" in
    ruopu|password|changeme|test|dev-internal-token|dev-jwt-secret|secret|admin)
      echo "[FAIL] $key 使用了示例/开发默认值：$value"
      fail=1
      return
      ;;
  esac
  echo "[PASS] $key 已设置（长度 ${#value}）"
}

if [ ! -f "$ENV_FILE" ]; then
  echo "[FAIL] 找不到 $ENV_FILE"
  exit 1
fi

echo "== 必填项 =="
check_set POSTGRES_PASSWORD 20
check_set RUOPU_APP_PASSWORD 20
check_set INTERNAL_SERVICE_TOKEN 32
check_set JWT_SECRET 32
check_set SERVER_NAME 4
check_set CORS_ORIGINS 8

db_user="$(env_get POSTGRES_USER)"
app_role="$(env_get RUOPU_APP_ROLE)"
if [ "$db_user" = "${app_role:-ruopu_app}" ]; then
  echo "[FAIL] 应用角色与数据库所有者同名（${db_user}）：超级用户会绕过 RLS"
  fail=1
else
  echo "[PASS] 应用角色 ${app_role:-ruopu_app} 与所有者 ${db_user} 分离"
fi

if [ "$(env_get POSTGRES_PASSWORD)" = "$(env_get RUOPU_APP_PASSWORD)" ]; then
  echo "[FAIL] 所有者口令与应用口令相同：最小权限失去意义"
  fail=1
fi

echo "== 模型通道 =="
llm_base="$(env_get LLM_BASE_URL)"
llm_key="$(env_get LLM_API_KEY)"
llm_model="$(env_get LLM_MODEL)"
allow_stub="$(env_get ALLOW_STUB)"
if [ -n "$llm_base" ] && [ -n "$llm_key" ] && [ -n "$llm_model" ]; then
  echo "[PASS] 真实模型通道已配置：$llm_model @ $llm_base"
elif [ "$allow_stub" = "1" ]; then
  echo "[WARN] 未配置真实模型，ALLOW_STUB=1 放行；本次部署的对话将走桩通道，不能作为交付验收"
else
  echo "[FAIL] 未配置 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL（确需桩通道请显式设 ALLOW_STUB=1）"
  fail=1
fi

echo "== 运营员 =="
ops_mail="$(env_get PLATFORM_OPERATOR_EMAIL)"
ops_pw="$(env_get PLATFORM_OPERATOR_PASSWORD)"
sales_mode="$(env_get SALES_MODE)"
if [ -n "$ops_mail" ] && [ -n "$ops_pw" ]; then
  echo "[PASS] 平台运营员已配置：$ops_mail"
elif [ "$sales_mode" = "private" ]; then
  echo "[PASS] 私有化形态：不部署运营台，无需平台运营员"
else
  echo "[WARN] 未配置平台运营员：运营台将无法登录（不影响租户端）"
fi

echo "== 首个管理员（仅私有化）=="
if [ "$sales_mode" = "private" ]; then
  owner_mail="$(env_get PRIVATE_OWNER_EMAIL)"
  owner_pw="$(env_get PRIVATE_OWNER_PASSWORD)"
  if [ -n "$owner_mail" ] && [ -n "$owner_pw" ]; then
    echo "[PASS] 首个管理员将在安装时创建：$owner_mail"
  else
    echo "[WARN] 未配置 PRIVATE_OWNER_EMAIL/PASSWORD：装完需在登录页手动初始化"
  fi
fi

echo "== 证书 =="
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$SKIP_CERTS" = "1" ]; then
  echo "[INFO] 预检阶段跳过证书检查（证书由入口层生成）"
elif [ -s "$root/deploy/tls/fullchain.pem" ] && [ -s "$root/deploy/tls/privkey.pem" ]; then
  echo "[PASS] deploy/tls 下证书就位"
else
  echo "[FAIL] 缺少 deploy/tls/fullchain.pem 或 privkey.pem"
  fail=1
fi

exit "$fail"
