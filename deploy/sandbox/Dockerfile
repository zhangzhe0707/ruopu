# 脚本执行沙箱镜像：非 root、只读根、无网络（网络与限额由运行参数控制）。
# 同时装 python 与 node：平台允许 python 与 node 两种脚本，镜像里少一种，
# 另一种就只能报「暂不支持」，那等于把限额做成能力缺失。
#
# 基础镜像：Debian slim 而不是 alpine。两者都能跑，但 alpine 的 apk 在本次网络下
# 会长时间卡在索引下载（同一网络里 Dockerfile 内 vs 手工容器表现不同，排查成本高）；
# Debian 的 apt 换清华源后稳定。构建时可用 --build-arg DEB_MIRROR 覆盖镜像源。
FROM python:3.12-slim-bookworm

ARG DEB_MIRROR=mirrors.tuna.tsinghua.edu.cn
RUN if [ -n "${DEB_MIRROR}" ]; then \
        if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
            sed -i "s|deb.debian.org|${DEB_MIRROR}|g" /etc/apt/sources.list.d/debian.sources; \
        fi; \
        if [ -f /etc/apt/sources.list ]; then \
            sed -i "s|deb.debian.org|${DEB_MIRROR}|g" /etc/apt/sources.list; \
        fi; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin --uid 10001 sandbox

WORKDIR /sandbox
COPY runner.py /sandbox/runner.py

# 根目录只读；唯一可写处是 tmpfs /tmp（运行参数里挂）
USER sandbox
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SANDBOX_TIMEOUT_SECONDS=10 \
    SANDBOX_MAX_OUTPUT=20000

ENTRYPOINT ["python", "/sandbox/runner.py"]
