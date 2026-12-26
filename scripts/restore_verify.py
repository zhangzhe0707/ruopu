#!/usr/bin/env python3
"""恢复核对：把恢复后的行数与备份清单逐项比较，并抽查一条真实内容。

只比总数不够——总数对上但内容错位（外键错、串租户）同样等于恢复失败，
所以额外核对：schema_migrations 数量、抽样文档标题、原文卷里的文件数。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

backup = Path(os.environ["BACKUP_DIR"])
pg_user = os.environ["PG_USER"]
pg_db = os.environ["PG_DB"]
project = os.environ["PROJECT"]


def psql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "compose", "-p", project, "exec", "-T", "postgres",
         "psql", "-U", pg_user, "-d", pg_db, "-tA", "-c", sql],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        return f"ERR:{out.stderr.strip()[:120]}"
    return out.stdout.strip()


def manifest() -> dict[str, str]:
    data: dict[str, str] = {}
    for line in (backup / "manifest.txt").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip()
    return data


expected = manifest()
failed = 0

print(f"{'表':<22}{'备份':>8}{'恢复后':>8}  结果")
for key, want in expected.items():
    if not key.startswith("rows."):
        continue
    table = key.split(".", 1)[1]
    got = psql(f"select count(*) from {table}")
    ok = (got == want) or (want == "n/a" and got.startswith("ERR"))
    failed += 0 if ok else 1
    print(f"{table:<22}{want:>8}{got:>8}  {'PASS' if ok else 'FAIL'}")

# schema_migrations 也要对上：迁移历史缺失意味着下一次迁移会重复执行
want_mig = expected.get("schema_migrations", "")
got_mig = psql("select count(*) from schema_migrations")
ok = got_mig == want_mig
failed += 0 if ok else 1
print(f"{'schema_migrations':<22}{want_mig:>8}{got_mig:>8}  {'PASS' if ok else 'FAIL'}")

# 抽样：恢复后的文档标题必须非空，且 pgvector 扩展在
sample = psql("select coalesce(max(title),'') from documents")
print(f"{'抽样文档标题':<22}{'':>8}{sample[:30]:>8}  {'PASS' if sample and not sample.startswith('ERR') else 'FAIL'}")
if not sample or sample.startswith("ERR"):
    failed += 1

vector = psql("select extversion from pg_extension where extname='vector'")
print(f"{'pgvector':<22}{'':>8}{vector:>8}  {'PASS' if vector and not vector.startswith('ERR') else 'FAIL'}")
if not vector or vector.startswith("ERR"):
    failed += 1

# 原文卷里的文件数：为 0 说明只恢复了库、没恢复原文
count = subprocess.run(
    ["docker", "run", "--rm", "-v", f"{project}_ruopu-data:/d:ro", "alpine:3.20",
     "sh", "-c", "find /d -type f | wc -l"],
    capture_output=True, text=True,
)
files = count.stdout.strip() or "0"
# 原文实际存在数据库 document_blobs 里（见 backup.sh 的说明），卷在
# SESSION_STORE=postgres 时本来就是空的——这里只作观察，不当作失败。
print(f"{'数据卷文件数':<22}{'':>8}{files:>8}  INFO")

want_bytes = expected.get("blob_bytes", "")
got_bytes = psql("select coalesce(sum(octet_length(data)),0) from document_blobs")
ok_bytes = (want_bytes == got_bytes) or (want_bytes == "0" and got_bytes == "0")
failed += 0 if ok_bytes else 1
print(f"{'原文字节数':<22}{want_bytes:>8}{got_bytes:>8}  {'PASS' if ok_bytes else 'FAIL'}")

print(f"\n核对结果：{'全部一致' if failed == 0 else f'{failed} 项不一致'}")
sys.exit(0 if failed == 0 else 1)
