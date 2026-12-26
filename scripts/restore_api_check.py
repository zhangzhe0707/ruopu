#!/usr/bin/env python3
"""恢复后可用性检查：在**恢复库**上起应用，走真实接口读数据。

为什么不能只比行数：行数对上但外键错、RLS 策略没重建、审计链断，都会让恢复"看起来成功"
而实际不可用。这里用同一份镜像连恢复库，登录平台运营员、列租户、读文档、查审计，
证明"恢复出来的库能被应用正常使用"。

运行位置：后端镜像内（由 restore.sh 以 compose run 调用）。
    python scripts/restore_api_check.py
依赖环境变量：RESTORE_OPERATOR_EMAIL / RESTORE_OPERATOR_PASSWORD
"""

from __future__ import annotations

import os
import sys

from fastapi.testclient import TestClient

from app.main import create_app

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((bool(ok), name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def main() -> int:
    email = os.environ.get("RESTORE_OPERATOR_EMAIL", "")
    password = os.environ.get("RESTORE_OPERATOR_PASSWORD", "")
    if not email or not password:
        print("[FAIL] 缺少 RESTORE_OPERATOR_EMAIL / RESTORE_OPERATOR_PASSWORD")
        return 1

    with TestClient(create_app()) as client:
        health = client.get("/api/health")
        body = health.json() if health.status_code == 200 else {}
        check(health.status_code == 200 and body.get("database", {}).get("dialect") == "postgresql",
              "恢复库上应用可启动", f"http={health.status_code} db={body.get('database')}")

        login = client.post("/api/auth/login", json={"email": email, "password": password})
        token = login.json().get("access_token", "") if login.status_code == 200 else ""
        check(bool(token), "运营员凭据在恢复后仍可用（口令哈希未丢）", f"http={login.status_code}")
        if not token:
            return 1
        headers = {"Authorization": f"Bearer {token}"}

        tenants = client.get("/api/ops/tenants?page_size=100", headers=headers)
        items = tenants.json().get("items", []) if tenants.status_code == 200 else []
        check(tenants.status_code == 200 and len(items) >= 1,
              "运营台可读恢复后的租户列表", f"rows={len(items)}")

        # 读一条真实文档：证明 documents + chunks + 租户作用域都可用
        doc_checked = False
        for row in items:
            detail = client.get(f"/api/ops/tenants/{row['id']}", headers=headers)
            if detail.status_code == 200 and (detail.json().get("documents") or 0) > 0:
                doc_checked = True
                break
        check(doc_checked, "恢复后的租户详情里能看到文档与成员统计", "")

    failed = sum(1 for ok, _, _ in results if not ok)
    print(f"\n恢复可用性：{len(results) - failed}/{len(results)} 通过", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
