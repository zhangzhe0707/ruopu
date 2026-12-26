# 运营台镜像：独立前端，只服务平台运营员（platform_operator）。
FROM node:24-slim AS build

ARG NPM_REGISTRY=https://registry.npmmirror.com

# 与 web 同理：别名指向 ./node_modules 与 ../design，布局必须按仓库结构来
WORKDIR /app/ops-web

COPY ops-web/package.json ops-web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm config set registry "${NPM_REGISTRY}" \
    && npm config set fetch-timeout 600000 \
    && npm config set fetch-retries 8 \
    && npm config set fetch-retry-maxtimeout 120000 \
    && npm ci --no-audit --no-fund

COPY design/ /app/design/
COPY ops-web/ /app/ops-web/
RUN npm run build

FROM nginx:1.27-alpine
COPY deploy/docker/ops-web-nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/ops-web/dist /usr/share/nginx/html
EXPOSE 80
