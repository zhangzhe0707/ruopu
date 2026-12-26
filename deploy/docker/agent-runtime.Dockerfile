# Agent 运行时镜像。
#
# 关键点：容器里必须监听 0.0.0.0，并且回调地址指向服务名而不是 127.0.0.1。
# 默认值（127.0.0.1）在分离容器里会指向自身——容器能起、健康检查也可能过，
# 但后端永远连不上它，模型网关调用也永远打回自己。
FROM node:24-slim

ARG NPM_REGISTRY=https://registry.npmmirror.com

ENV NODE_ENV=production \
    RUNTIME_HOST=0.0.0.0 \
    RUNTIME_PORT=8090

WORKDIR /app

COPY agent-runtime/package.json agent-runtime/package-lock.json ./
# DSH 及其依赖接近 400 个包，是三个前端镜像里最重的一步。
# 只装生产依赖 + 复用缓存 + 拉长超时，否则在内网/慢网下必然中途超时。
RUN --mount=type=cache,target=/root/.npm \
    npm config set registry "${NPM_REGISTRY}" \
    && npm config set fetch-timeout 600000 \
    && npm config set fetch-retries 8 \
    && npm config set fetch-retry-maxtimeout 120000 \
    && npm ci --omit=dev --no-audit --no-fund

COPY agent-runtime/src ./src

RUN useradd --create-home --uid 10001 ruopu \
    && mkdir -p /data \
    && chown -R ruopu:ruopu /data /app

USER ruopu

EXPOSE 8090
CMD ["node", "src/index.mjs"]
