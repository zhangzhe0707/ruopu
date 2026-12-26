# Agent 运行时的离线构建变体：依赖直接取自仓库里已验证的 node_modules。
#
# 什么时候用它：构建机访问 npm registry 不稳定（本项目实测在 BuildKit 里
# 反复 ETIMEDOUT），而仓库里已有一份跑过全部用例的 node_modules。
# 它与 agent-runtime.Dockerfile 的运行时行为完全一致，差别只在"依赖从哪来"：
#   agent-runtime.Dockerfile          npm ci（默认，可复现性最好）
#   agent-runtime.offline.Dockerfile  拷贝现成 node_modules（弱网/离线可用）
#
# 使用方法（BuildKit 具名上下文，见 scripts/build_runtime_offline.sh）：
#   docker build -f deploy/docker/agent-runtime.offline.Dockerfile \
#     --build-context deps=agent-runtime -t ruopu-agent-runtime:latest .
# 具名上下文不受仓库根 .dockerignore 影响，所以 node_modules 能进得来；
# 主构建上下文仍然排除它，常规 npm ci 路径不会因为这份 1.4 GB 变慢。
FROM node:24-slim

ENV NODE_ENV=production \
    RUNTIME_HOST=0.0.0.0 \
    RUNTIME_PORT=8090

WORKDIR /app

COPY --from=deps package.json package-lock.json ./
COPY --from=deps node_modules ./node_modules
COPY --from=deps src ./src

RUN useradd --create-home --uid 10001 ruopu \
    && mkdir -p /data \
    && chown -R ruopu:ruopu /data /app

USER ruopu

EXPOSE 8090
CMD ["node", "src/index.mjs"]
