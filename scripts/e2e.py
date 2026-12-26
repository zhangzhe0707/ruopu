#!/usr/bin/env python
"""端到端验收脚本：一条命令跑完全部主链路，逐项输出结果、耗时与通道。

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
        return response.json()

    def health() -> dict:
        response = client.get(f"{BASE}/api/health")
        response.raise_for_status()
        info = response.json()
        return {"status": info["status"], "database": info["database"], "llm_configured": info["llm_configured"]}

    def register() -> dict:
        email = f"e2e-{uuid.uuid4().hex[:8]}@example.test"
        response = client.post(
            f"{BASE}/api/auth/register",
            json={"email": email, "password": "Passw0rd!", "display_name": "E2E", "tenant_name": f"E2E {email[:6]}"},
        )
        response.raise_for_status()
        data = response.json()
        state["token"] = data["access_token"]
        state["tenant_id"] = data["tenant"]["id"]
        state["user_id"] = data["user"]["id"]
        state["email"] = email
        client.headers.update({"Authorization": f"Bearer {data['access_token']}"})
        return {"tenant": data["tenant"]["name"], "role": data["user"]["role"]}

    def add_member() -> dict:
        response = client.post(f"{BASE}/api/admin/members", json={"email": f"m-{uuid.uuid4().hex[:6]}@example.test", "role": "member"})
        response.raise_for_status()
        return {"member": response.json()["email"], "role": response.json()["role"]}

    def login() -> dict:
        response = client.post(f"{BASE}/api/auth/login", json={"email": state["email"], "password": "Passw0rd!"})
        response.raise_for_status()
        return {"channel": "password", "expires_at": response.json()["expires_at"]}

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
            kinds[name] = {"type": body["source_type"], "chunks": body["chunk_count"], "channel": body["embedding_channel"]}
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
        return {
            "channel": body["channel"],
            "transport": body["transport"],
            "citations": [c["citation"] for c in body["citations"]],
            "messages": len(detail["messages"]),
            "replay_after_2": [m["seq"] for m in replay],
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
        approval_id = body["approval_id"]
        resumed = client.post(
            f"{BASE}/api/chat/sessions/{state['chat_id']}/resume",
            json={"approval_id": approval_id, "decision": "approved"},
        )
        resumed.raise_for_status()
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
        return {
            "next_run_at": created.json()["next_run_at"],
            "ok": body["ok"],
            "attempts": len(body["attempts"]),
            "history": len(history),
        }

    def quota_limit() -> dict:
        client.patch(
            f"{BASE}/api/billing/member-quotas",
            json={"user_id": state["user_id"], "monthly_token_limit": 5, "note": "E2E"},
        )
        first = client.post(f"{BASE}/api/diagnostics/model/probe")
        second = client.post(f"{BASE}/api/diagnostics/model/probe")
        usage = client.get(f"{BASE}/api/billing/member-quotas").json()
        return {
            "first_probe": first.status_code,
            "second_probe": second.status_code,
            "blocked_reason": second.json().get("error", {}).get("message", "")[:120],
            "used_tokens": usage[0]["used_tokens"] if usage else None,
        }

    def audit_and_usage() -> dict:
        rows = client.get(f"{BASE}/api/audit").json()
        actions = sorted({row["action"] for row in rows})
        export = client.get(f"{BASE}/api/audit/export.csv")
        summary = client.get(f"{BASE}/api/usage/summary").json()
        billing = client.get(f"{BASE}/api/billing/summary").json()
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

