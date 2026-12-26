#!/usr/bin/env bash
# 端到端冒烟：登录 → 建会话 → 一轮对话 → 知识入库 → 检索 → 用量
set -Eeuo pipefail

BASE="${BASE:-http://127.0.0.1:8080}"
EMAIL="${SMOKE_EMAIL:-smoke+$(date +%s)@example.com}"
PASSWORD="${SMOKE_PASSWORD:-Smoke123!}"

say() { printf '\n== %s ==\n' "$1"; }

say "健康检查"
curl -sS "${BASE}/api/health" | head -c 400; echo

say "注册租户并登录"
TOKEN="$(curl -sS -X POST "${BASE}/api/auth/register" \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"${EMAIL}\",\"password\":\"${PASSWORD}\",\"display_name\":\"冒烟\",\"tenant_name\":\"冒烟租户\"}" \
  | python -c 'import json,sys; print(json.load(sys.stdin).get("access_token",""))')"
if [[ -z "${TOKEN}" ]]; then echo "登录失败"; exit 1; fi
echo "token 获取成功（已省略）"

AUTH=(-H "Authorization: Bearer ${TOKEN}")

say "创建会话"
SESSION_ID="$(curl -sS -X POST "${BASE}/api/sessions" "${AUTH[@]}" \
  -H 'Content-Type: application/json' -d '{"title":"冒烟会话"}' \
  | python -c 'import json,sys; print(json.load(sys.stdin).get("id",""))')"
echo "session=${SESSION_ID}"

say "对话一轮"
curl -sS -X POST "${BASE}/api/sessions/${SESSION_ID}/turns" "${AUTH[@]}" \
  -H 'Content-Type: application/json' -d '{"content":"用一句话介绍你自己"}' | head -c 600; echo

say "知识入库"
curl -sS -X POST "${BASE}/api/knowledge/documents" "${AUTH[@]}" \
  -H 'Content-Type: application/json' \
  -d '{"title":"报销制度","content":"差旅报销需在出差结束后 15 个工作日内提交。","source_type":"text"}' | head -c 400; echo

say "检索"
curl -sS -X POST "${BASE}/api/knowledge/search" "${AUTH[@]}" \
  -H 'Content-Type: application/json' -d '{"query":"报销多久内提交","top_k":3}' | head -c 600; echo

say "用量"
curl -sS "${BASE}/api/usage/summary" "${AUTH[@]}" | head -c 400; echo

say "冒烟完成"

