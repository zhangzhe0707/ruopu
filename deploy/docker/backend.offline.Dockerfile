# 后端镜像的离线变体：依赖从仓库里的 vendor/wheels 安装，不访问任何包索引。
#
# 什么时候用它：构建机到 PyPI/镜像站的网络不稳（本项目实测 BuildKit 拉大 wheel
# 反复 ReadTimeout，而普通容器下载正常）。wheelhouse 由
# scripts/fetch_wheels.sh 生成，内容是 requirements 的完整二进制依赖（cp312 manylinux）。
#
# 与 backend.Dockerfile 的差别只有"依赖从哪来"，运行行为完全一致。
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

COPY backend/requirements.txt backend/requirements-prod.txt ./
COPY vendor/wheels /wheels
# --no-index：显式禁止回落到网络。缺 wheel 时直接失败并列出缺哪个，
# 而不是"看起来装上了、其实装的是别的版本"。
RUN pip install --no-index --find-links=/wheels \
    -r requirements.txt -r requirements-prod.txt \
    && rm -rf /wheels

COPY backend/ /app/backend/
COPY scripts/pg_rls_setup.py /app/scripts/pg_rls_setup.py
COPY scripts/deploy_smoke.py /app/scripts/deploy_smoke.py

RUN useradd --create-home --uid 10001 ruopu \
    && mkdir -p /data \
    && chown -R ruopu:ruopu /data /app

USER ruopu

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
