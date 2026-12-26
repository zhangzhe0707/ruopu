#!/usr/bin/env python3
"""私有化部署的首次初始化：创建第一个管理员与团队。

为什么需要它：`/api/auth/bootstrap` 是接口，但「一条命令部署」不能要求客户
装完再去 curl。这一步把初始化纳入部署流程，客户拿到口令文件就能登录。

四个判断，按顺序：
  1. 读不到 /meta → 失败（后端没起来，后面的都没意义）；
  2. 非 private 形态 → 跳过（SaaS 的账号来自自助开通，不需要引导）；
  3. 已初始化 → 跳过（用已有管理员登录，不覆盖口令）；
  4. 未初始化 → 用环境变量里的凭据创建。

并发初始化（两台机器同时装、或有人手工点过）会返回 403：此时重新读一次状态，
只要系统确实已初始化就按成功处理，避免把正常的竞态报成部署失败。

只用标准库，既能跑在宿主机，也能跑在 backend 容器里（离线客户机常常没有 python3）。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

API = os.environ.get("BOOTSTRAP_API", "http://127.0.0.1:8080/api").rstrip("/")
EMAIL = os.environ.get("OWNER_EMAIL", "").strip()
PASSWORD = os.environ.get("OWNER_PASSWORD", "")
TEAM = os.environ.get("OWNER_TEAM_NAME", "").strip() or "Ruopu"
DISPLAY = os.environ.get("OWNER_DISPLAY_NAME", "").strip() or (
    EMAIL.split("@")[0] if EMAIL else ""
)


def call(method: str, path: str, body=None, timeout: float = 20):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            payload = raw.decode("utf-8", "replace")[:200]
        return exc.code, payload
    except Exception as exc:  # noqa: BLE001
        return 0, f"{exc.__class__.__name__}: {exc}"


def main() -> int:
    status, meta = call("GET", "/meta")
    if status != 200 or not isinstance(meta, dict):
        print(f"[FAIL] 读不到 /meta（http={status}）：{meta}")
        return 1

    if meta.get("sales_mode") != "private":
        print(f"[SKIP] 当前形态 {meta.get('sales_mode')}：账号由自助开通创建，无需引导初始化")
        return 0
    if meta.get("initialized"):
        print("[PASS] 系统已初始化，跳过（请用已有管理员登录）")
        return 0

    if not EMAIL or not PASSWORD:
        print("[FAIL] 缺少 OWNER_EMAIL 或 OWNER_PASSWORD")
        return 1

    status, body = call(
        "POST",
        "/auth/bootstrap",
        {
            "email": EMAIL,
            "password": PASSWORD,
            "display_name": DISPLAY,
            "tenant_name": TEAM,
        },
    )
    if status == 200 and isinstance(body, dict) and body.get("access_token"):
        print(f"[PASS] 已创建首个管理员 {EMAIL}，团队「{TEAM}」")
        return 0

    status2, meta2 = call("GET", "/meta")
    if isinstance(meta2, dict) and meta2.get("initialized"):
        print("[PASS] 系统已被初始化（并发），本次跳过")
        return 0

    print(f"[FAIL] 初始化失败（http={status}）：{body}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
