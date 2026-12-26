#!/usr/bin/env python3
"""容器部署后的端到端验收（只用标准库，跑在宿主机/WSL 上，走真实对外端口）。

它验证的是「部署链路」而不是「单元逻辑」：
  - 请求全部经过 nginx → 后端（租户端/运营台/HTTPS 三条入口各一次）；
  - 对话必须落到 DSH 运行时（channel=dsh），而不是回落到平台网关；
  - 高风险工具必须真的走人工审批，批准后才执行。

没有真实模型时（SMOKE_EXPECT_LIVE=0）对话一项记为 SKIP，不记 PASS——
桩通道能跑通只说明管道没断，不能作为交付证据。
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid

API = os.environ.get("SMOKE_API", "http://127.0.0.1:3000/api")
TLS_API = os.environ.get("SMOKE_TLS_API", "https://127.0.0.1:8443/api")
OPS_API = os.environ.get("SMOKE_OPS_API", "http://127.0.0.1:3001/api")
OPS_EMAIL = os.environ.get("SMOKE_OPERATOR_EMAIL", "")
OPS_PASSWORD = os.environ.get("SMOKE_OPERATOR_PASSWORD", "")
EXPECT_LIVE = os.environ.get("SMOKE_EXPECT_LIVE", "1") == "1"
# 形态：saas 用自助开通 + 运营台；private 用安装时创建的管理员，且没有运营台。
SALES_MODE = os.environ.get("SMOKE_SALES_MODE", "saas").strip().lower()
OWNER_EMAIL = os.environ.get("SMOKE_OWNER_EMAIL", "").strip()
OWNER_PASSWORD = os.environ.get("SMOKE_OWNER_PASSWORD", "")
PRIVATE = SALES_MODE == "private"

results: list[tuple[str, str, str]] = []
_insecure = ssl.create_default_context()
_insecure.check_hostname = False
_insecure.verify_mode = ssl.CERT_NONE


def record(state: str, name: str, detail: str = "") -> None:
    results.append((state, name, detail))
    print(f"[{state}] {name}" + (f" — {detail}" if detail else ""))


def call(base: str, method: str, path: str, body=None, token: str = "", timeout: float = 60):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    context = _insecure if base.startswith("https://") else None
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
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
    stamp = uuid.uuid4().hex[:8]

    # 1. 三条入口都要通：HTTP 租户端、HTTPS、运营台
    status, health = call(API, "GET", "/health", timeout=15)
    if status == 200 and isinstance(health, dict) and health.get("database", {}).get("ok"):
        record("PASS", "租户端 HTTP 入口可用", f"dialect={health['database'].get('dialect')}")
        if health["database"].get("dialect") != "postgresql":
            record("FAIL", "运行在 PostgreSQL 上", f"dialect={health['database'].get('dialect')}")
    else:
        record("FAIL", "租户端 HTTP 入口可用", f"http={status} body={health}")

    status, health_tls = call(TLS_API, "GET", "/health", timeout=15)
    record(
        "PASS" if status == 200 else "FAIL",
        "HTTPS 入口可用（证书校验关闭，仅验证链路）",
        f"http={status}",
    )

    # 2. 取账号：SaaS 走自助开通；私有化用安装流程创建的管理员登录。
    #    私有化还要额外证明三件事：形态对、自助注册确实关了、系统已完成初始化——
    #    这三条任何一条不成立，"私有化交付"就是名义上的。
    meta: dict = {}
    status, meta_payload = call(API, "GET", "/meta", timeout=15)
    if isinstance(meta_payload, dict):
        meta = meta_payload

    if PRIVATE:
        record(
            "PASS" if meta.get("sales_mode") == "private" else "FAIL",
            "形态为私有化单租户",
            f"sales_mode={meta.get('sales_mode')}",
        )
        record(
            "PASS" if meta.get("self_signup") is False else "FAIL",
            "自助注册已关闭",
            f"self_signup={meta.get('self_signup')}",
        )
        record(
            "PASS" if meta.get("initialized") is True else "FAIL",
            "系统已完成初始化（首个管理员已创建）",
            f"initialized={meta.get('initialized')}",
        )
        blocked_status, _ = call(TLS_API, "POST", "/auth/register", {
            "email": f"blocked-{stamp}@smoke.test",
            "password": "Passw0rd!2026",
            "display_name": "不应创建",
            "tenant_name": "不应创建",
        })
        record(
            "PASS" if blocked_status == 403 else "FAIL",
            "注册接口被拒（403）",
            f"http={blocked_status}",
        )
        if not (OWNER_EMAIL and OWNER_PASSWORD):
            record("FAIL", "管理员登录", "未提供 SMOKE_OWNER_EMAIL / SMOKE_OWNER_PASSWORD")
            return finish()
        status, owner = call(TLS_API, "POST", "/auth/login", {
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
        })
        if status != 200 or not isinstance(owner, dict):
            record("FAIL", "管理员登录（私有化既有账号）", f"http={status} body={owner}")
            return finish()
        token = owner["access_token"]
        tenant_id = owner["tenant"]["id"]
        record("PASS", "管理员登录（私有化既有账号）", f"tenant={tenant_id[:14]}…")
    else:
        # SaaS：注册新租户，顺带走一遍 TLS 上的写路径
        email = f"deploy-{stamp}@smoke.test"
        status, owner = call(TLS_API, "POST", "/auth/register", {
            "email": email,
            "password": "Passw0rd!2026",
            "display_name": "部署验收",
            "tenant_name": f"部署验收-{stamp}",
        })
        if status != 200 or not isinstance(owner, dict):
            record("FAIL", "自助开通租户", f"http={status} body={owner}")
            return finish()
        token = owner["access_token"]
        tenant_id = owner["tenant"]["id"]
        record("PASS", "自助开通租户（HTTPS）", f"tenant={tenant_id[:14]}…")

    status, me = call(API, "GET", "/auth/me", token=token)
    record(
        "PASS" if status == 200 and me.get("tenant_id") == tenant_id else "FAIL",
        "令牌可换回身份",
        f"http={status} role={(me or {}).get('role')}",
    )

    # 3. 知识入库 + 检索（向量落在 pgvector）
    status, doc = call(API, "POST", "/knowledge/text", {
        "title": "付款管理办法",
        "content": "第二条 标准付款账期为发票签收后 45 个自然日。\n第三条 预付款比例上限为合同总额的 30%。",
        "source_type": "md",
    }, token=token)
    record(
        "PASS" if status == 200 and int(doc.get("chunk_count", 0)) >= 1 else "FAIL",
        "知识入库并分块",
        f"http={status} chunks={(doc or {}).get('chunk_count')} channel={(doc or {}).get('embedding_channel')}",
    )
    status, found = call(API, "POST", "/knowledge/search", {"query": "付款账期多少天", "top_k": 3}, token=token)
    hits = (found or {}).get("hits") or []
    record(
        "PASS" if status == 200 and hits else "FAIL",
        "检索有命中（pgvector 路径）",
        f"engine={(found or {}).get('fusion', {}).get('engine') or (found or {}).get('engine')} hits={len(hits)}",
    )

    # 4. 对话必须经过 DSH 运行时
    status, session = call(API, "POST", "/chat/sessions", {"title": f"部署验收-{stamp}"}, token=token)
    chat_id = (session or {}).get("id")
    record("PASS" if status == 200 and chat_id else "FAIL", "创建任务（会话）", f"http={status}")
    if chat_id:
        status, turn = call(API, "POST", f"/chat/sessions/{chat_id}/messages",
                            {"content": "标准付款账期是多少天？", "use_knowledge": True}, token=token, timeout=180)
        channel = ""
        reply = ""
        if status == 200 and isinstance(turn, dict):
            channel = str(turn.get("channel") or turn.get("turn", {}).get("channel") or "")
            reply = str(turn.get("reply") or "")
        if not reply:
            _, detail = call(API, "GET", f"/chat/sessions/{chat_id}", token=token)
            for message in (detail or {}).get("messages") or []:
                if message.get("role") == "assistant" and message.get("content"):
                    reply = message["content"]
                    channel = channel or str(message.get("channel") or "")
        if not EXPECT_LIVE:
            # 说清"被跳过"而不是"没配置"：模型可能已配置但不可用（额度、网络），
            # 这两种情况对交付结论的影响不同，运维要能一眼看出是哪种。
            record(
                "SKIP",
                "真实模型对话",
                f"按 ALLOW_STUB 跳过真实模型验收（实际 channel={channel or '空'}），不计入交付证据",
            )
        elif channel == "dsh":
            record("PASS", "对话经 DSH 运行时完成（真实模型）", f"channel={channel} 回答片段={reply[:40]!r}")
        else:
            record("FAIL", "对话经 DSH 运行时完成（真实模型）", f"channel={channel or '空'} 回答片段={reply[:40]!r}")

    # 5. 高风险工具：审批闸门必须真的挡住
    call(API, "POST", "/skills", {
        "key": f"echo.probe.{stamp}",
        "name": "部署验收回声",
        "kind": "tool",
        "risk_level": "high",
        "handler": "echo",
    }, token=token)
    status, invoked = call(API, "POST", f"/skills/echo.probe.{stamp}/invoke",
                           {"arguments": {"text": "approved-only"}}, token=token)
    approval_id = (invoked or {}).get("approval_id")
    pending = (invoked or {}).get("status") == "pending_approval" and bool(approval_id)
    record("PASS" if pending else "FAIL", "高风险调用转入人工审批", f"status={(invoked or {}).get('status')}")
    if pending:
        status, decided = call(API, "POST", f"/approvals/{approval_id}/decision",
                               {"status": "approved"}, token=token)
        executed = (decided or {}).get("status") == "executed"
        record("PASS" if executed else "FAIL", "批准后真实执行", f"status={(decided or {}).get('status')}")

    # 6. 用量与审计要在 RLS 下正常写入
    status, usage = call(API, "GET", "/usage/summary", token=token)
    record("PASS" if status == 200 else "FAIL", "用量计量可读（RLS 下）",
           f"tokens={(usage or {}).get('tokens_used')}")
    status, audit = call(API, "GET", "/audit?limit=20", token=token)
    rows = (audit or {}).get("items") if isinstance(audit, dict) else audit
    record("PASS" if status == 200 and rows else "FAIL", "审计留痕可读（RLS 下）",
           f"rows={len(rows or [])}")

    # 7. 运营台：跨租户可见 + 能定位到刚开通的租户。
    #    私有化形态不交付运营台，这一项按设计跳过（不是"没测"，是"不该有"）。
    if PRIVATE:
        record("SKIP", "运营台登录", "私有化形态不交付运营台（设计如此）")
    elif OPS_EMAIL and OPS_PASSWORD:
        status, ops = call(OPS_API, "POST", "/auth/login",
                           {"email": OPS_EMAIL, "password": OPS_PASSWORD})
        ops_token = (ops or {}).get("access_token", "") if isinstance(ops, dict) else ""
        record("PASS" if status == 200 and ops_token else "FAIL", "运营台登录", f"http={status}")
        if ops_token:
            # page_size 的接口上限是 100（超出直接 422），按上限取一页即可：
            # 这里是"能不能看到刚开通的租户"，不是分页正确性验证。
            status, tenants = call(OPS_API, "GET", "/ops/tenants?page_size=100", token=ops_token)
            items = (tenants or {}).get("items") if isinstance(tenants, dict) else tenants
            seen = any(str(row.get("id")) == tenant_id for row in items or [])
            record("PASS" if status == 200 and seen else "FAIL",
                   "运营台跨租户可见（含刚开通的租户）",
                   f"可见 {len(items or [])} 个租户，含目标租户={seen}")
    else:
        record("SKIP", "运营台登录", "未配置平台运营员")

    return finish()


def finish() -> int:
    passed = sum(1 for state, _, _ in results if state == "PASS")
    failed = sum(1 for state, _, _ in results if state == "FAIL")
    skipped = sum(1 for state, _, _ in results if state == "SKIP")
    print(f"\n总计 {passed} PASS / {failed} FAIL / {skipped} SKIP（共 {len(results)} 项）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
