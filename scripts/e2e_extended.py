#!/usr/bin/env python
"""端到端验收（前端重设计 + 业务扩展）。

覆盖：模型接入配置、接入密钥签发/停用、审批收件箱、租户字段扩展、
通道诊断、运营台租户总览与停用/恢复（含恢复后原令牌可用）。

前置：后端已启动，且进程环境中配置了 PLATFORM_OPERATOR_EMAIL / PLATFORM_OPERATOR_PASSWORD。
用法：
    BASE=http://127.0.0.1:8080 python scripts/e2e_extended.py
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
OPS_EMAIL = os.environ.get("PLATFORM_OPERATOR_EMAIL", "").strip()
OPS_PASSWORD = os.environ.get("PLATFORM_OPERATOR_PASSWORD", "")
TOKENS_OUT = Path(os.environ.get("TOKENS_OUT", "tmp/evidence/.tokens.json"))

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    line = f"[{'PASS' if ok else 'FAIL'}] {name}"
    if detail:
        line += f"  —  {detail}"
    print(line, flush=True)
    (PASSED if ok else FAILED).append(name)


def call(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    headers: dict | None = None,
) -> httpx.Response:
    head = dict(headers or {})
    if token:
        head["Authorization"] = f"Bearer {token}"
    return httpx.request(method, f"{BASE}/api{path}", json=body, headers=head, timeout=60)


def main() -> int:
    stamp = secrets.token_hex(3)
    email = f"e2e-{stamp}@verify.test"

    health = call("GET", "/health")
    check("后端健康", health.status_code == 200 and health.json().get("status") == "ok", health.text[:120])

    register = call(
        "POST",
        "/auth/register",
        body={"email": email, "password": "E2ePassw0rd!", "display_name": "E2E", "tenant_name": f"E2E-{stamp}"},
    )
    check("注册租户", register.status_code == 200, register.text[:160])
    owner = register.json()
    token = owner["access_token"]
    tenant_id = owner["tenant"]["id"]

    # 1. 模型接入：支持环境变量名与加密保存；从不回显明文
    initial = call("GET", "/admin/model-config", token=token)
    check("模型配置可读", initial.status_code == 200, initial.text[:120])
    saved = call(
        "PUT",
        "/admin/model-config",
        token=token,
        body={
            "base_url": "https://e2e.invalid/v1/",
            "model": "e2e-chat",
            "embedding_model": "e2e-embed",
            "api_key_env": "E2E_MODEL_KEY",
            "enabled": True,
        },
    )
    check("模型配置可写", saved.status_code == 200, saved.text[:160])
    payload = saved.json()
    check("base URL 末尾斜杠规范化", payload.get("base_url") == "https://e2e.invalid/v1", str(payload.get("base_url")))
    check("未配置密钥时如实回报 secret_present=false", payload.get("secret_present") is False)
    encrypted_secret = "e2e-encrypted-only-123456"
    encrypted = call(
        "PUT",
        "/admin/model-config",
        token=token,
        body={
            "base_url": "https://e2e.invalid/v1",
            "model": "e2e-chat",
            "embedding_model": "e2e-embed",
            "enabled": True,
            "api_key": encrypted_secret,
        },
    )
    check(
        "接入密钥可加密保存且不回显",
        encrypted.status_code == 200
        and encrypted.json().get("secret_source") == "encrypted"
        and encrypted_secret not in encrypted.text,
        encrypted.text[:160],
    )
    cleared = call(
        "PUT",
        "/admin/model-config",
        token=token,
        body={
            "base_url": "https://e2e.invalid/v1",
            "model": "e2e-chat",
            "embedding_model": "e2e-embed",
            # 清除密钥时必须先停用租户通道，否则「启用了却没有密钥」会被校验拒绝；
            # 停用后诊断探活自然回落平台默认渠道。
            "enabled": False,
            "clear_api_key": True,
        },
    )
    check("接入密钥可清除并回落平台渠道", cleared.status_code == 200, cleared.text[:160])
    rejected = call(
        "PUT",
        "/admin/model-config",
        token=token,
        body={"base_url": "https://x.test/v1", "model": "m", "api_key_env": "K", "secret": "sk-must-not-echo"},
    )
    check(
        "拒绝未声明的凭据字段且不回显",
        rejected.status_code == 422 and "sk-must-not-echo" not in rejected.text,
        rejected.text[:160],
    )

    # 2. 租户字段扩展
    patched = call(
        "PATCH",
        "/admin/tenant",
        token=token,
        body={"plan": "enterprise", "is_dedicated": True, "branding": {"display_name": "E2E Agent"}},
    )
    check("租户字段扩展可写", patched.status_code == 200 and patched.json().get("plan") == "enterprise", patched.text[:160])
    tenant_now = call("GET", "/admin/tenant", token=token).json()
    check(
        "租户字段可读回",
        tenant_now.get("is_dedicated") is True and tenant_now.get("branding", {}).get("display_name") == "E2E Agent",
    )

    # 3. 接入密钥：签发 → 可用 → 停用幂等 → 失效
    issued = call("POST", "/auth/api-keys", token=token, body={"name": "e2e"})
    check("密钥签发", issued.status_code == 200 and issued.json().get("secret", "").startswith("lk_"), issued.text[:100])
    key_id = issued.json()["id"]
    secret = issued.json()["secret"]
    usable = call("GET", "/auth/me", headers={"X-API-Key": secret})
    check("密钥可鉴权", usable.status_code == 200, usable.text[:100])
    first = call("POST", f"/auth/api-keys/{key_id}/revoke", token=token)
    second = call("POST", f"/auth/api-keys/{key_id}/revoke", token=token)
    check(
        "密钥停用幂等",
        first.status_code == 200 and second.status_code == 200 and first.json()["revoked_at"] == second.json()["revoked_at"],
    )
    blocked_key = call("GET", "/auth/me", headers={"X-API-Key": secret})
    check("停用后密钥失效", blocked_key.status_code == 401, blocked_key.text[:100])

    # 4. 审批收件箱：高风险调用 → 待审批 → 批准
    skill = call(
        "POST",
        "/skills",
        token=token,
        body={"key": "sandbox.run", "name": "脚本执行", "kind": "tool", "risk_level": "high", "handler": "sandbox.run"},
    )
    check("注册高风险工具", skill.status_code == 200, skill.text[:120])
    invoked = call("POST", "/skills/sandbox.run/invoke", token=token, body={"arguments": {"code": "print(1)"}})
    check(
        "高风险调用进入待审批",
        invoked.status_code == 200 and invoked.json().get("status") == "pending_approval",
        invoked.text[:160],
    )
    approval_id = invoked.json().get("approval_id", "")
    listing = call("GET", "/approvals?status=pending", token=token).json()
    check("审批列表包含该单", any(row["id"] == approval_id for row in listing))
    decided = call("POST", f"/approvals/{approval_id}/decision", token=token, body={"status": "approved", "reason": ""})
    check("审批可批准", decided.status_code == 200, decided.text[:160])

    # 5. 通道诊断
    diag = call("GET", "/diagnostics/model", token=token)
    check("通道诊断可读", diag.status_code == 200 and "channel" in diag.json(), diag.text[:120])
    probe = call("POST", "/diagnostics/model/probe", token=token)
    check(
        "探活跑通（未配置真实模型时为桩）",
        probe.status_code == 200 and probe.json().get("mode") in {"stub", "live"},
        probe.text[:160],
    )
    direct = call("POST", "/diagnostics/model/direct", token=token, body={"messages": [{"role": "user", "content": "ping"}]})
    direct_available = bool(diag.json().get("direct_channel", {}).get("available"))
    if direct_available:
        check(
            "直连通道在已配置平台模型时可对照调用",
            direct.status_code == 200
            and direct.json().get("channel", {}).get("kind") == "direct",
            direct.text[:160],
        )
    else:
        check("直连通道在未配置平台模型时明确拒绝", direct.status_code == 502, direct.text[:120])

    # 6. 运营台：总览 → 详情 → 停用 → 恢复
    if not (OPS_EMAIL and OPS_PASSWORD):
        check("运营员已配置", False, "缺少 PLATFORM_OPERATOR_EMAIL / PLATFORM_OPERATOR_PASSWORD")
    else:
        ops_login = call("POST", "/auth/login", body={"email": OPS_EMAIL, "password": OPS_PASSWORD})
        check("运营员登录", ops_login.status_code == 200, ops_login.text[:160])
        ops_token = ops_login.json()["access_token"]
        check("运营员角色正确", ops_login.json()["user"]["role"] == "platform_operator")

        ops_list = call("GET", "/ops/tenants?page=1&page_size=50", token=ops_token)
        items = ops_list.json().get("items", []) if ops_list.status_code == 200 else []
        check("运营台租户总览包含该租户", any(row["id"] == tenant_id for row in items), ops_list.text[:120])
        check("运营台不暴露内部运维租户", all(row["slug"] != "ruopu-ops" for row in items))

        detail = call("GET", f"/ops/tenants/{tenant_id}", token=ops_token)
        check("运营台详情可读", detail.status_code == 200 and detail.json().get("plan") == "enterprise", detail.text[:160])

        owner_denied = call("GET", "/ops/tenants", token=token)
        check("普通 owner 被拒", owner_denied.status_code == 403, owner_denied.text[:120])

        suspend = call("POST", f"/ops/tenants/{tenant_id}/status", token=ops_token, body={"status": "suspended"})
        check("停用租户", suspend.status_code == 200 and suspend.json().get("status") == "suspended", suspend.text[:160])
        blocked = call("GET", "/auth/me", token=token)
        check("停用后成员令牌被拦", blocked.status_code == 403, blocked.text[:120])
        blocked_login = call("POST", "/auth/login", body={"email": email, "password": "E2ePassw0rd!"})
        check("停用后登录被拦", blocked_login.status_code == 403, blocked_login.text[:120])

        restore = call("POST", f"/ops/tenants/{tenant_id}/status", token=ops_token, body={"status": "active"})
        check("恢复租户", restore.status_code == 200 and restore.json().get("status") == "active", restore.text[:160])
        resumed = call("GET", "/auth/me", token=token)
        check("恢复后原令牌可用", resumed.status_code == 200 and resumed.json().get("tenant_id") == tenant_id, resumed.text[:120])

        TOKENS_OUT.parent.mkdir(parents=True, exist_ok=True)
        TOKENS_OUT.write_text(
            json.dumps({"member": token, "operator": ops_token, "tenant_id": tenant_id, "email": email}, ensure_ascii=False),
            encoding="utf-8",
        )

    print(f"\n通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    if FAILED:
        print("失败项：" + "、".join(FAILED))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
