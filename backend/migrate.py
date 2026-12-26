"""命令行迁移入口：python migrate.py [--verbose]"""

from __future__ import annotations

import argparse

from app.core import db
from app.core.migrations import ensure_schema


def main() -> int:
    parser = argparse.ArgumentParser(description="执行 Ruopu 数据库迁移")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    applied = ensure_schema(verbose=args.verbose)
    print(f"dialect={db.dialect_name()} applied={len(applied)}")
    for name in applied:
        print(f"  + {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

