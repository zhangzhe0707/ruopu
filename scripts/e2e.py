#!/usr/bin/env python
"""端到端验收脚本：一条命令跑完全部主链路，逐项输出结果、耗时与通道。

每一步都带业务断言（`require`）：检索第一名是否为预期文档、引用是否非空、
审批是否先挂起再执行、工作流是否真正成功、配额超限是否返回 429……
不成立直接记为 FAIL，而不是「链路能跑通」就算通过。

用法：
    python scripts/e2e.py                      # 默认 http://127.0.0.1:8080
    BASE=http://127.0.0.1:8080 python scripts/e2e.py

前置：后端与 agent-runtime 已启动（scripts/dev_up.sh）。
说明：未配置 .env 时全部使用桩模型，输出里会明确标注通道为 stub。
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080").rstrip("/")
RUNTIME = os.environ.get("RUNTIME", "http://127.0.0.1:8090").rstrip("/")

RESULTS: list[dict] = []


def require(condition: bool, message: str) -> None:
    """业务断言：不成立就抛错，由 step() 记为 FAIL。

    以前各步骤只把观测值放进 detail，哪怕命中不是预期文档、配额没拦截、
    工作流失败，也照样 PASS——链路通了不等于结果对。这里把预期写死。
    """
    if not condition:
        raise AssertionError(message)


def step(name: str, fn) -> dict:
    started = time.time()
    try:
        detail = fn()
        ok = True
        error = ""
    except Exception as exc:  # noqa: BLE001
        detail = None
        ok = False
        error = f"{exc.__class__.__name__}: {exc}"
    elapsed = int((time.time() - started) * 1000)
    RESULTS.append({"name": name, "ok": ok, "ms": elapsed, "detail": detail, "error": error})
    flag = "PASS" if ok else "FAIL"
    print(f"[{flag}] {name} ({elapsed} ms)")
    if detail is not None:
        print(f"       {json.dumps(detail, ensure_ascii=False)[:400]}")
    if error:
        print(f"       {error[:400]}")
    return {"ok": ok, "detail": detail, "error": error}


def pdf_bytes(text: str | None) -> bytes:
    content = b""
    if text:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_samples() -> dict[str, bytes]:
    from docx import Document as DocxDocument
    from openpyxl import Workbook
    from pptx import Presentation

    samples: dict[str, bytes] = {}
    samples["policy.md"] = "# 差旅政策\n\n出差结束后 15 个工作日内提交报销单。\n".encode()
    samples["notes.txt"] = "年假每年 10 天，需提前 3 个工作日在系统申请。\n".encode()
    samples["manual.pdf"] = pdf_bytes("Password reset requires an email verification code.")

    docx = DocxDocument()
    docx.add_paragraph("新员工入职需完成信息安全培训。")
    buffer = io.BytesIO()
    docx.save(buffer)
    samples["guide.docx"] = buffer.getvalue()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "预算"
    sheet.append(["部门", "预算"])
    sheet.append(["研发", "一百二十万元"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    samples["budget.xlsx"] = buffer.getvalue()

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "季度目标：客户续约率达到 90%"
    buffer = io.BytesIO()
    presentation.save(buffer)
    samples["deck.pptx"] = buffer.getvalue()
    return samples


def main() -> int:
    client = httpx.Client(timeout=120)
    state: dict = {}

    print(f"BASE={BASE}  RUNTIME={RUNTIME}\n")

    def runtime_info() -> dict:
        token_file = Path(__file__).resolve().parents[1] / "data" / ".internal_token"
        token = os.environ.get("INTERNAL_SERVICE_TOKEN") or (token_file.read_text().strip() if token_file.exists() else "")
        response = client.get(f"{RUNTIME}/healthz", headers={"x-internal-token": token})
        response.raise_for_status()
        info = response.json()
        require(info.get("kernel") == "deepseek-harness", f"内核应为 deepseek-harness，实际 {info.get('kernel')!r}")
        require(bool(info.get("dsh_version")), "healthz 未返回 DSH 版本")
        return info

    def health() -> dict:
        response = client.get(f"{BASE}/api/health")
        response.raise_for_status()
        info = response.json()
        require(info.get("database", {}).get("ok") is True, "数据库健康检查未通过")
        require("llm_configured" in info, "health 未返回 llm_configured")
        return {"status": info["status"], "database": info["database"], "llm_configured": info["llm_configured"]}

    def register() -> dict:
        email = f"e2e-{uuid.uuid4().hex[:8]}@example.test"
        response = client.post(
            f"{BASE}/api/auth/register",
            json={"email": email, "password": "Passw0rd!", "display_name": "E2E", "tenant_name": f"E2E {email[:6]}"},
        )
        response.raise_for_status()
        data = response.json()
        require(data["user"]["role"] == "owner", f"首个用户角色应为 owner，实际 {data['user']['role']!r}")
        state["token"] = data["access_token"]
        state["tenant_id"] = data["tenant"]["id"]
        state["user_id"] = data["user"]["id"]
        state["email"] = email
        client.headers.update({"Authorization": f"Bearer {data['access_token']}"})
        return {"tenant": data["tenant"]["name"], "role": data["user"]["role"]}

    def add_member() -> dict:
        response = client.post(f"{BASE}/api/admin/members", json={"email": f"m-{uuid.uuid4().hex[:6]}@example.test", "role": "member"})
        response.raise_for_status()
        require(response.json()["role"] == "member", "新增成员角色应为 member")
        return {"member": response.json()["email"], "role": response.json()["role"]}

    def login() -> dict:
        response = client.post(f"{BASE}/api/auth/login", json={"email": state["email"], "password": "Passw0rd!"})
        response.raise_for_status()
        body = response.json()
        require(body.get("token_type") == "bearer", f"令牌类型应为 bearer，实际 {body.get('token_type')!r}")
        require(bool(body.get("access_token")), "登录未返回 access_token")
        require(body["user"]["email"] == state["email"], "登录返回的用户与请求不一致")
        require(body["tenant"]["id"] == state["tenant_id"], "登录返回的租户与注册时不一致")
        require(bool(body.get("expires_at")), "登录未返回 expires_at")
        return {"token_type": body["token_type"], "expires_at": body["expires_at"]}

    def upload() -> dict:
        samples = make_samples()
        kinds = {}
        for name, data in samples.items():
            response = client.post(
                f"{BASE}/api/knowledge/documents",
                files={"file": (name, data, "application/octet-stream")},
                data={"title": name, "visibility": "tenant"},
            )
            response.raise_for_status()
            body = response.json()
            require(body["chunk_count"] > 0, f"{name} 没有切出任何分块")
            require(body["embedding_channel"] in ("keyword", "semantic"), f"{name} 嵌入通道异常：{body['embedding_channel']!r}")
            kinds[name] = {"type": body["source_type"], "chunks": body["chunk_count"], "channel": body["embedding_channel"]}
        require(len(kinds) == 6, f"应上传 6 种格式，实际 {len(kinds)}")
        return kinds

    def retrieve() -> dict:
        out = {}
        for query, expected in [
            ("报销多久内提交", "policy.md"),
            ("年假几天", "notes.txt"),
            ("password reset", "manual.pdf"),
            ("信息安全培训", "guide.docx"),
            ("研发预算", "budget.xlsx"),
            ("客户续约率", "deck.pptx"),
        ]:
            response = client.post(f"{BASE}/api/knowledge/search", json={"query": query, "top_k": 3})
            response.raise_for_status()
            body = response.json()
            hits = body["hits"]
            top = hits[0]["title"] if hits else None
            citation = hits[0]["citation"] if hits else None
            require(top == expected, f"查询「{query}」第一名应为 {expected}，实际 {top!r}")
            require(bool(citation), f"查询「{query}」命中缺少引用")
            out[query] = {"channel": body["channel"], "top": top, "hit": top == expected, "citation": hits[0]["citation"] if hits else None}
        return out

    def chat() -> dict:
        created = client.post(f"{BASE}/api/chat/sessions", json={"title": "E2E 对话"})
        created.raise_for_status()
        chat_id = created.json()["id"]
        state["chat_id"] = chat_id
        first = client.post(
            f"{BASE}/api/chat/sessions/{chat_id}/messages", json={"content": "报销多久内要提交？", "use_knowledge": True}
        )
        first.raise_for_status()
        body = first.json()
        second = client.post(
            f"{BASE}/api/chat/sessions/{chat_id}/messages", json={"content": "逾期怎么办？", "use_knowledge": True}
        )
        second.raise_for_status()
        detail = client.get(f"{BASE}/api/chat/sessions/{chat_id}").json()
        replay = client.get(f"{BASE}/api/chat/sessions/{chat_id}/events?after_seq=2").json()
        require(bool(body["citations"]), "带知识检索的对话没有返回引用")
        require(len(detail["messages"]) == 4, f"两轮对话应有 4 条消息，实际 {len(detail['messages'])}")
        replay_seqs = [m["seq"] for m in replay]
        require(len(replay_seqs) == 2 and min(replay_seqs) > 2, f"after_seq=2 应只回放后两条，实际 {replay_seqs}")
        return {
            "channel": body["channel"],
            "transport": body["transport"],
            "citations": [c["citation"] for c in body["citations"]],
            "messages": len(detail["messages"]),
            "replay_after_2": replay_seqs,
        }

    def tool_flow() -> dict:
        client.post(
            f"{BASE}/api/skills",
            json={"key": "sandbox.run", "name": "脚本执行", "kind": "tool", "risk_level": "high", "handler": "sandbox.run"},
        )
        invoked = client.post(
            f"{BASE}/api/chat/sessions/{state['chat_id']}/tools",
            json={"key": "sandbox.run", "arguments": {"language": "python", "code": "print(1+1)"}},
        )
        invoked.raise_for_status()
        body = invoked.json()
        require(body.get("status") == "pending_approval", f"高风险工具应挂起待审批，实际 {body.get('status')!r}")
        require(bool(body.get("approval_id")), "待审批结果缺少 approval_id")
        approval_id = body["approval_id"]
        resumed = client.post(
            f"{BASE}/api/chat/sessions/{state['chat_id']}/resume",
            json={"approval_id": approval_id, "decision": "approved"},
        )
        resumed.raise_for_status()
        require(resumed.json().get("status") == "executed", f"批准后应执行，实际 {resumed.json().get('status')!r}")
        return {
            "first_status": body["status"],
            "after_approval": resumed.json()["status"],
            "sandbox_executed": resumed.json().get("result", {}).get("executed"),
        }

    def workflow() -> dict:
        created = client.post(
            f"{BASE}/api/workflows",
            json={
                "name": "E2E 编排",
                "mode": "sequential",
                "steps": [
                    {"key": "collect", "instruction": "收集信息"},
                    {"key": "draft", "instruction": "起草结论"},
                ],
            },
        )
        created.raise_for_status()
        workflow_id = created.json()["id"]
        run = client.post(f"{BASE}/api/workflows/{workflow_id}/run", json={"input": "端到端验收"})
        run.raise_for_status()
        body = run.json()
        nodes = [a["node_key"] for a in body["artifacts"]]
        require(body.get("status") == "succeeded", f"工作流应成功结束，实际 {body.get('status')!r}")
        require(nodes == ["collect", "draft"], f"工作流节点应与定义一致，实际 {nodes}")
        return {"status": body["status"], "nodes": [a["node_key"] for a in body["artifacts"]], "executor": body["artifacts"][0]["executor"]}

    def schedule() -> dict:
        created = client.post(
            f"{BASE}/api/schedules",
            json={"name": "E2E 定时", "cron": "*/30 * * * *", "prompt": "生成一条状态摘要", "retries": 1},
        )
        created.raise_for_status()
        schedule_id = created.json()["id"]
        run = client.post(f"{BASE}/api/schedules/{schedule_id}/run")
        run.raise_for_status()
        body = run.json()
        history = client.get(f"{BASE}/api/schedules/{schedule_id}/runs").json()
        require(body.get("ok") is True, "立即执行定时任务失败")
        require(len(body.get("attempts", [])) >= 1, "定时任务没有执行记录")
        require(len(history) >= 1, "定时任务历史为空")
        return {
            "next_run_at": created.json()["next_run_at"],
            "ok": body["ok"],
            "attempts": len(body["attempts"]),
            "history": len(history),
        }

    def quota_limit() -> dict:
        # 前面的步骤已经消耗了 token，直接设 5 会让首次探活也 429。
        # 先拿当前用量，再把额度压到「刚好多 1 个 token」：一次探活后必然越线。
        current = client.patch(
            f"{BASE}/api/billing/member-quotas",
            json={"user_id": state["user_id"], "monthly_token_limit": 1_000_000_000, "note": "E2E 基线"},
        )
        current.raise_for_status()
        used_before = int(current.json().get("used_tokens") or 0)
        limit = used_before + 1
        client.patch(
            f"{BASE}/api/billing/member-quotas",
            json={"user_id": state["user_id"], "monthly_token_limit": limit, "note": "E2E"},
        )
        first = client.post(f"{BASE}/api/diagnostics/model/probe")
        second = client.post(f"{BASE}/api/diagnostics/model/probe")
        usage = client.get(f"{BASE}/api/billing/member-quotas").json()
        require(first.status_code == 200, f"额度内首次探活应 200（used={used_before}, limit={limit}），实际 {first.status_code}")
        require(second.status_code == 429, f"超额后探活应 429（limit={limit}），实际 {second.status_code}")
        blocked = second.json().get("error", {}).get("message", "")
        require(bool(blocked), "429 响应没有可读的拦截原因")
        require("额度" in blocked, f"429 原因应指向成员额度，实际：{blocked}")
        return {
            "first_probe": first.status_code,
            "second_probe": second.status_code,
            "blocked_reason": blocked[:120],
            "used_tokens": usage[0]["used_tokens"] if usage else None,
        }

    def audit_and_usage() -> dict:
        rows = client.get(f"{BASE}/api/audit").json()
        actions = sorted({row["action"] for row in rows})
        export = client.get(f"{BASE}/api/audit/export.csv")
        summary = client.get(f"{BASE}/api/usage/summary").json()
        billing = client.get(f"{BASE}/api/billing/summary").json()
        require(len(rows) > 0, "审计列表为空")
        require(export.status_code == 200 and export.text.strip().count("\n") > 1, "审计 CSV 导出为空或失败")
        require(summary["tokens_used"] > 0, "用量汇总的 token 数为 0")
        return {
            "audit_entries": len(rows),
            "audit_actions": actions[:10],
            "csv_status": export.status_code,
            "csv_rows": export.text.strip().count("\n"),
            "tokens": summary["tokens_used"],
            "requests": summary["requests"],
            "cost": billing["total_cost"],
        }

    runtime = step("runtime health (DSH version)", runtime_info)
    channel = runtime["detail"]["kernel_version"] if runtime["ok"] else "unknown"
    print()
    step("backend health", health)
    step("register tenant + owner", register)
    step("add member", add_member)
    step("login", login)
    step("upload 6 formats", upload)
    step("retrieve with citations", retrieve)
    step("chat multi-turn + citations", chat)
    step("tool approval interrupt + resume", tool_flow)
    step("workflow run", workflow)
    step("schedule run + history", schedule)
    step("quota exceeded", quota_limit)
    step("audit + usage", audit_and_usage)

    failed = [item for item in RESULTS if not item["ok"]]
    print()
    print(f"通道: route=stub-or-live | dsh={channel} | llm_configured={os.environ.get('LLM_CONFIGURED', 'unknown')}")
    print(f"合计 {len(RESULTS)} 项，失败 {len(failed)} 项")
    if failed:
        for item in failed:
            print(f"  FAILED: {item['name']} -> {item['error'][:200]}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
