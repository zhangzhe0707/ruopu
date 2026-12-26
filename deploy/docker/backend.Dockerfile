# 后端镜像：应用与运维脚本同镜像。
#
# 同一镜像承担两个角色，靠命令区分：
#   migrate 步骤：以数据库所有者身份执行迁移 + 建最小权限角色 + 应用 RLS
#   应用进程   ：以非超级用户角色（ruopu_app）连接，开启 RLS
# 这样「建表权限」不会跟着应用一起跑，最小权限是真的。
FROM python:3.12-slim-bookworm

# 默认走清华镜像；网络可达官方源时可覆盖 --build-arg PIP_INDEX=https://pypi.org/simple
ARG PIP_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

COPY backend/requirements.txt backend/requirements-prod.txt ./
# 构建容器的网络比宿主机更容易抖：给足超时与重试，并用 BuildKit 缓存复用已下载的 wheel
# （重试与重建都不会重新下载）。这两个参数是"能不能在弱网下建出来"的关键，
# 没有它们时一次 20 秒的读超时就会让整次部署失败。
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 60 --retries 20 -i "${PIP_INDEX}" \
    -r requirements.txt -r requirements-prod.txt

# 保留仓库布局：脚本按 parents[1]/backend 定位应用与迁移，布局变了会找不到
COPY backend/ /app/backend/
COPY scripts/pg_rls_setup.py /app/scripts/pg_rls_setup.py
COPY scripts/deploy_smoke.py /app/scripts/deploy_smoke.py
# 首次初始化与端到端验收都可能在「宿主机没有 python3」的离线机器上运行，
# 所以这两份脚本必须随镜像走，用 `compose exec backend python /app/scripts/...` 执行。
COPY scripts/bootstrap_owner.py /app/scripts/bootstrap_owner.py

RUN useradd --create-home --uid 10001 ruopu \
    && mkdir -p /data \
    && chown -R ruopu:ruopu /data /app

USER ruopu

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
