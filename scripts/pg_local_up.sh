#!/usr/bin/env bash
# 免提权的本地 PostgreSQL + pgvector（无 Docker、无 root 时用）。
#
# 场景：手头只有一台普通用户账号的机器，装不了系统包，但要在真库上跑迁移与测试。
# 做法：从 ftp.postgresql.org 下源码编译到 $PREFIX，源码编译 pgvector 进同一 prefix，
#       initdb 出用户态集群，监听 127.0.0.1:$PORT，口令随机生成并只落在本地文件。
#
# 用法：
#   bash scripts/pg_local_up.sh                     # 默认 16.16 / 端口 5433 / ~/pg16
#   PGVER=16.16 PORT=5434 PREFIX=$HOME/pg16b bash scripts/pg_local_up.sh
#
# 幂等：已完成的阶段会跳过。日志在 $STAGE/build.log。
set -uo pipefail

PGVER="${PGVER:-16.16}"
PORT="${PORT:-5433}"
PREFIX="${PREFIX:-$HOME/pg16}"
STAGE="${STAGE:-$HOME/pg-probe}"
DATA="$PREFIX/data"
LOG="$STAGE/build.log"
STATUS="$STAGE/status.txt"
TARBALL="postgresql-${PGVER}.tar.bz2"
PWFILE="$STAGE/.pgpw"

mkdir -p "$STAGE"
: > "$LOG"

phase() { echo "=== PHASE $1 ===" | tee -a "$STATUS" >/dev/null; echo "--- $1 ---" >> "$LOG"; }
fail() { echo "=== FAIL:$1 ===" | tee -a "$STATUS"; exit 1; }

phase download
[ -s "$STAGE/$TARBALL" ] || curl -fsSL --retry 3 -m 900 \
  "https://ftp.postgresql.org/pub/source/v${PGVER}/${TARBALL}" -o "$STAGE/$TARBALL" >> "$LOG" 2>&1 || fail download

phase extract
[ -d "$STAGE/postgresql-${PGVER}" ] || tar -xjf "$STAGE/$TARBALL" -C "$STAGE" >> "$LOG" 2>&1 || fail extract

phase configure
if [ ! -f "$STAGE/postgresql-${PGVER}/config.status" ]; then
  cd "$STAGE/postgresql-${PGVER}" && ./configure --prefix="$PREFIX" >> "$LOG" 2>&1 || fail configure
fi

phase make
if [ ! -x "$STAGE/postgresql-${PGVER}/src/backend/postgres" ]; then
  cd "$STAGE/postgresql-${PGVER}" && make -j"$(nproc)" >> "$LOG" 2>&1 || fail make
fi

phase install
if [ ! -x "$PREFIX/bin/postgres" ]; then
  cd "$STAGE/postgresql-${PGVER}" && make install >> "$LOG" 2>&1 || fail install
fi

phase pgvector
if [ ! -f "$PREFIX/share/extension/vector.control" ]; then
  cd "$STAGE"
  [ -d "$STAGE/pgvector/.git" ] || git clone --quiet https://github.com/pgvector/pgvector.git "$STAGE/pgvector" >> "$LOG" 2>&1 || fail pgvector
  cd "$STAGE/pgvector"
  latest="$(git tag -l 'v*' | sort -V | tail -1)"
  [ -n "$latest" ] && git checkout --quiet "$latest"
  echo "pgvector tag=$latest" >> "$LOG"
  make PG_CONFIG="$PREFIX/bin/pg_config" >> "$LOG" 2>&1 || fail pgvector
  make install PG_CONFIG="$PREFIX/bin/pg_config" >> "$LOG" 2>&1 || fail pgvector
fi

phase initdb
if [ ! -f "$DATA/PG_VERSION" ]; then
  if [ ! -s "$PWFILE" ]; then
    head -c 24 /dev/urandom | base64 | tr -d '\n=+/' | cut -c1-24 > "$PWFILE"
    chmod 600 "$PWFILE"
  fi
  "$PREFIX/bin/initdb" -D "$DATA" -U ruopu -A scram-sha-256 --pwfile="$PWFILE" \
    -E UTF8 --locale=C.UTF-8 >> "$LOG" 2>&1 || fail initdb
fi

phase config
CONF="$DATA/postgresql.conf"
if ! grep -qE "^port = ${PORT}$" "$CONF"; then
  cat >> "$CONF" <<EOF

# ruopu 本地开发集群（免提权，用户态）
port = ${PORT}
listen_addresses = 'localhost'
unix_socket_directories = '/tmp'
max_connections = 100
shared_buffers = 256MB
# 会话时区必须是 UTC：应用按朴素 UTC 读写，非 UTC 会话会让时间整体偏移
timezone = 'UTC'
EOF
fi
if ! grep -q "ruopu dev" "$DATA/pg_hba.conf"; then
  cat >> "$DATA/pg_hba.conf" <<EOF

# ruopu dev: 口令认证（scram），不使用 trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
EOF
fi

phase start
"$PREFIX/bin/pg_isready" -h 127.0.0.1 -p "$PORT" >/dev/null 2>&1 \
  || "$PREFIX/bin/pg_ctl" -D "$DATA" -l "$STAGE/server.log" -w -t 60 start >> "$LOG" 2>&1 || fail start

phase createdb
export PGPASSWORD="$(cat "$PWFILE")"
for db in ruopu ruopu_test; do
  exists="$("$PREFIX/bin/psql" -h 127.0.0.1 -p "$PORT" -U ruopu -d postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname='${db}'" 2>/dev/null || true)"
  [ "$exists" = "1" ] || "$PREFIX/bin/createdb" -h 127.0.0.1 -p "$PORT" -U ruopu "$db" >> "$LOG" 2>&1 || fail createdb
done

phase extension
"$PREFIX/bin/psql" -h 127.0.0.1 -p "$PORT" -U ruopu -d ruopu_test -v ON_ERROR_STOP=1 \
  -c "CREATE EXTENSION IF NOT EXISTS vector;" >> "$LOG" 2>&1 || fail extension

phase done
echo "postgres=$("$PREFIX/bin/postgres" --version)"
echo "pgsql  = $PREFIX/bin/psql"
echo "port   = $PORT"
echo "口令文件 = $PWFILE （不要提交，不要贴进日志）"
echo "DATABASE_URL=postgresql+psycopg://ruopu:<口令>@127.0.0.1:${PORT}/ruopu"
echo "=== DONE ===" | tee -a "$STATUS"
