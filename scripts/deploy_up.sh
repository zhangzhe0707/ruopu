#!/usr/bin/env bash
# 一条命令部署单实例（兼容入口）。
#
# 真正的实现在 scripts/deploy_engine.sh：六阶段可重入引擎（预检 → 制品 → 数据层 →
# 应用层 → 入口层 → 验证），带 journal、快照、断点续跑与回滚。
# 本脚本只做转发，保证旧用法与脚本引用继续可用：
#
#   bash scripts/deploy_up.sh                       # 默认 private（单客户私有化）
#   bash scripts/deploy_up.sh --saas                # 多租户 SaaS（含运营台）
#   bash scripts/deploy_up.sh --skip-build          # 镜像已就绪：只重启与验收（离线安装走这条）
#   bash scripts/deploy_up.sh --allow-stub          # 暂不接模型，先装起来（对话走桩，不算交付证据）
#   bash scripts/deploy_up.sh --resume              # 从上次失败的阶段续跑
#   bash scripts/deploy_up.sh --plan                # 只看阶段计划，不执行
#   bash scripts/deploy_up.sh --rollback latest     # 回滚到最近一次快照
#   SERVER_NAME=agent.example.com bash scripts/deploy_up.sh
#
# 原有参数（--private/--saas/--with-ops/--allow-stub/--offline/--skip-build/
# --skip-runtime-build）与未知参数 exit 2 的行为都在引擎里保持不变。
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec bash "$ROOT/scripts/deploy_engine.sh" "$@"
