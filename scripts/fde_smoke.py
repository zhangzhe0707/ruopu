#!/usr/bin/env python3
"""FDE 实施台账的冒烟（只走公开 HTTP 接口，不碰数据库）。

覆盖四类语义，都是这个模块区别于普通 CRUD 的地方：
  1) 阶段必须逐段推进，且推进必须携带可核对证据；
  2) 当前阶段的必检项没做完，不允许离开；
  3) 实施令牌只在本项目范围内有效，且能吊销；
  4) 管理端接口只对平台运营员开放，普通租户管理员拿到 403。

用法：
  python scripts/fde_smoke.py                       # 读 .env.deploy 与 deploy/secrets
  FDE_API=http://127.0.0.1:3001/api   FDE_OPERATOR_EMAIL=ops@corp.local   FDE_OPERATOR_PASSWORD=... python scripts/fde_smoke.py

为什么单独要一个冒烟：FDE 的三条硬规则（证据推进、必检项门禁、令牌范围）都是服务端语义，
只看接口返回 200 证明不了。这个脚本改一条规则就该变红。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
results: list[tuple[bool, str, str]] = []


def record(ok: bool, title: str, detail: str = "") -> None:
    results.append((ok, title, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {title}" + (f" — {detail}" if detail else ""))


def call(base: str, method: str, path: str, *, body=None, token=None, fde_token=None, raw=False):
    url = f"{base.rstrip('/')}{path}"
    data = None
    headers = {"accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["content-type"] = "application/json"
    if token:
        headers["authorization"] = f"Bearer {token}"
    if fde_token:
        headers["X-FDE-Token"] = fde_token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = resp.read()
            return resp.status, (payload if raw else json.loads(payload or b"{}"))
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            parsed = json.loads(payload or b"{}")
        except json.JSONDecodeError:
            parsed = {"raw": payload[:200].decode("utf-8", "replace")}
        return exc.code, parsed


def env_get(key: str) -> str:
    """先看进程环境，再退回 .env.deploy：容器里跑时没有 .env.deploy 也成立。"""
    if os.environ.get(key):
        return os.environ[key].strip()
    env_file = ROOT / ".env.deploy"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return ""


def operator_password() -> str:
    if os.environ.get("FDE_OPERATOR_PASSWORD"):
        return os.environ["FDE_OPERATOR_PASSWORD"].strip()
    secret = ROOT / "deploy/secrets/ops_password.txt"
    return secret.read_text(encoding="utf-8").strip() if secret.exists() else ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=os.environ.get("FDE_API", "http://127.0.0.1:3000/api"))
    args = parser.parse_args()
    base = args.base

    email = env_get("PLATFORM_OPERATOR_EMAIL")
    password = operator_password()
    if not email or not password:
        print("[FAIL] 缺少运营员凭据：设 FDE_OPERATOR_EMAIL/FDE_OPERATOR_PASSWORD，"
              "或让 .env.deploy 与 deploy/secrets/ops_password.txt 可读", file=sys.stderr)
        return 2

    status, body = call(base, "POST", "/auth/login", body={"email": email, "password": password})
    token = body.get("access_token") or body.get("token") or ""
    record(status == 200 and bool(token), "运营员登录", f"http={status}")
    if not token:
        return 1

    code = f"e2e-{int(time.time()) % 100000}"
    status, body = call(
        base, "POST", "/fde/projects", token=token,
        body={"code": code, "customer_name": "验收客户", "mode": "private", "owner": "交付工程师"},
    )
    project_id = body.get("id") or body.get("project", {}).get("id") or ""
    record(status in (200, 201) and bool(project_id), "创建实施项目", f"http={status} id={project_id[:12]}")
    if not project_id:
        return 1

    status, body = call(base, "GET", "/fde/projects", token=token)
    rows = body.get("items") or body.get("projects") or []
    record(status == 200 and any(r.get("code") == code for r in rows), "列表含新建项目", f"共 {len(rows)} 项")

    status, body = call(base, "GET", f"/fde/projects/{project_id}", token=token)
    stages = body.get("stages") or {}
    project = body.get("project", {})
    record(status == 200 and len(stages) == 6, "详情返回六个阶段", f"stages={len(stages)}")
    record(project.get("stage") == "assess", "初始阶段为 assess", f"stage={project.get('stage')}")

    # 规则 1：无证据推进必须被拒
    status, body = call(base, "POST", f"/fde/projects/{project_id}/stage/advance", token=token,
                        body={"stage": "configure"})
    err = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("message")
    record(status == 422, "无证据推进被拒", f"http={status} {str(err or '')[:40]}")

    # 规则 2：必检项未完成时不允许离开当前阶段
    status, body = call(base, "POST", f"/fde/projects/{project_id}/stage/advance", token=token,
                        body={"stage": "configure", "evidence_kind": "preflight",
                              "evidence_ref": "tmp/preflight.log", "summary": "预检通过"})
    record(status in (409, 422), "必检项未完成时推进被拒", f"http={status}")

    # 把 assess 的必检项做完（非必检项故意留空，验证它们不拦路）
    ok_all = True
    for key in ("env_preflight", "network_reachability", "resource_baseline"):
        st, _ = call(base, "POST", f"/fde/projects/{project_id}/checklist/{key}", token=token,
                     body={"status": "done", "evidence_ref": f"evidence/{key}.txt"})
        ok_all = ok_all and st in (200, 201)
    record(ok_all, "必检项置为 done")

    status, body = call(base, "POST", f"/fde/projects/{project_id}/stage/advance", token=token,
                        body={"stage": "configure", "evidence_kind": "preflight",
                              "evidence_ref": "tmp/preflight.log", "summary": "预检通过"})
    record(status in (200, 201), "带证据推进到 configure", f"http={status}")

    status, body = call(base, "POST", f"/fde/projects/{project_id}/stage/advance", token=token,
                        body={"stage": "deploy", "evidence_kind": "deploy_log",
                              "evidence_ref": "x.log", "summary": "跳段"})
    record(status in (409, 422), "跳段推进被拒", f"http={status}")

    status, body = call(base, "GET", "/fde/acceptance", token=token)
    board = body.get("projects") or {}
    record(status == 200 and (board.get("total") or 0) >= 1, "验收看板可见项目",
           f"total={board.get('total')}")

    # 实施令牌：只在本项目范围内有效，可吊销
    status, body = call(base, "POST", f"/fde/projects/{project_id}/tokens", token=token,
                        body={"name": "e2e", "scopes": "runs:write,evidence:write"})
    fde_token = body.get("plaintext") or ""
    token_row = body.get("token") or {}
    record(status in (200, 201) and fde_token.startswith("fde_"), "签发实施令牌", f"http={status}")

    status, body = call(base, "POST", "/fde/runs", fde_token=fde_token,
                        body={"kind": "install", "mode": "private", "summary": "e2e 安装"})
    run_id = (body.get("run") or {}).get("id") or body.get("id") or ""
    record(status in (200, 201) and bool(run_id), "令牌可开运行", f"http={status} run={run_id[:10]}")

    if run_id:
        status, _ = call(base, "POST", f"/fde/runs/{run_id}/events", fde_token=fde_token,
                         body={"events": [{"event_id": "e1", "stage": "preflight", "status": "succeeded"}]})
        record(status in (200, 201), "令牌可上报事件", f"http={status}")
        status, _ = call(base, "POST", f"/fde/runs/{run_id}/finish", fde_token=fde_token,
                         body={"status": "succeeded", "exit_code": 0, "summary": "e2e"})
        record(status in (200, 201), "令牌可结束运行", f"http={status}")
        status, body = call(base, "GET", f"/fde/runs/{run_id}", token=token)
        record(status == 200 and (body.get("run", {}).get("status") == "succeeded"), "运行详情可读",
               f"http={status} status={body.get('run', {}).get('status')}")

    # 吊销后立即失效（撤销不是「下次再说」）
    status, _ = call(base, "POST", f"/fde/projects/{project_id}/tokens/{token_row.get('id')}/revoke",
                     token=token, body={})
    record(status in (200, 201), "吊销实施令牌", f"http={status}")
    status, _ = call(base, "POST", "/fde/runs", fde_token=fde_token, body={"kind": "install"})
    record(status in (401, 403), "吊销后令牌立即失效", f"http={status}")

    # 越权：普通租户管理员
    email2 = f"fde-e2e-{int(time.time()) % 100000}@tenant.test"
    status, body = call(base, "POST", "/auth/register",
                        body={"email": email2, "password": "Fde-E2e-Passw0rd-2026", "tenant_name": "FDE 越权测试"})
    tenant_token = body.get("access_token") or body.get("token") or ""
    if tenant_token:
        status, _ = call(base, "GET", "/fde/projects", token=tenant_token)
        record(status == 403, "普通租户管理员访问 FDE 被拒", f"http={status}")

    passed = sum(1 for ok, _, _ in results if ok)
    failed = len(results) - passed
    print(f"\n总计 {passed} PASS / {failed} FAIL（共 {len(results)} 项）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
