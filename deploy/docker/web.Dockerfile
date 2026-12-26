# 租户端镜像。design/ 是 web 的共享设计层（@design 别名指向 ../design），
# 只复制 web/ 会让构建直接失败在 @design/styles/tokens.css 上。
FROM node:24-slim AS build

ARG NPM_REGISTRY=https://registry.npmmirror.com

# 目录布局必须与仓库一致：vite 配置把 vue/reka-ui 别名指向 ./node_modules，
# 把 @design 指向 ../design。若在 /app 装依赖再切到 /app/web 构建，
# 别名会指向不存在的 /app/web/node_modules/vue，构建直接失败。
WORKDIR /app/web

COPY web/package.json web/package-lock.json ./
# 容器内拉 tarball 比宿主机更容易超时：给足超时与重试，并用 BuildKit 缓存
# 复用已下载的包（web / ops-web / runtime 三个镜像共享同一个 npm 缓存）。
RUN --mount=type=cache,target=/root/.npm \
    npm config set registry "${NPM_REGISTRY}" \
    && npm config set fetch-timeout 600000 \
    && npm config set fetch-retries 8 \
    && npm config set fetch-retry-maxtimeout 120000 \
    && npm ci --no-audit --no-fund

COPY design/ /app/design/
COPY web/ /app/web/
RUN npm run build

FROM nginx:1.27-alpine
COPY deploy/docker/web-nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/web/dist /usr/share/nginx/html
EXPOSE 80
