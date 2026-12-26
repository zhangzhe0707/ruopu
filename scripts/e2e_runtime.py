#!/usr/bin/env python
"""运行时加固端到端验收（两组独立验证，可脚本复跑）。

第一组 crash      —— 进程被强杀之后：不留悬挂、重启后能对账、进行中的回合不被误判
第二组 fairness   —— 租户闸门、超时、输出上限、跨租户 404、独享路由与回落

用法（在 ruopu 目录）：
    .venv/Scripts/python.exe scripts/e2e_runtime.py                # 两组都跑
    .venv/Scripts/python.exe scripts/e2e_runtime.py --group crash
    .venv/Scripts/python.exe scripts/e2e_runtime.py --group fairness

依赖：.venv 里的 uvicorn/fastapi；agent-runtime 的 node_modules 已安装。
输出：每条用例一行 PASS/FAIL，退出码非零表示存在失败。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
RUNTIME = ROOT / "agent-runtime"
REASON = "回合在执行中中断（运行时重启或进程崩溃），请重试"
INTERNAL_TOKEN = "e2e-runtime-token"

RESULTS: list[tuple[str, str, bool, str]] = []


# ---------------------------------------------------------------- 基础设施

def python_exe() -> str:
    candidate = ROOT / ".venv" / "Scripts" / "python.exe"
    return str(candidate) if candidate.exists() else sys.executable


def node_exe() -> str:
    configured = os.environ.get("NODE_BIN")
    if configured:
        return configured
    bundled = Path("C:/Users/z.zhang/.elo/runtimes/elo-runtime/dependencies/node/bin/node.exe")
    return str(bundled) if bundled.exists() else "node"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http(method: str, url: str, *, token: str | None = None, body: dict | None = None,
         headers: dict | None = None, timeout: float = 30.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("content-type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw


def wait_ok(url: str, *, timeout: float = 30.0, headers: dict | None = None) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = http("GET", url, headers=headers, timeout=3)
            if status == 200:
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)
    raise RuntimeError(f"等待 {url} 超时")


def record(group: str, name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((group, name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] ({group}) {name}" + (f" — {detail}" if detail else ""), flush=True)


class MockUpstream(BaseHTTPRequestHandler):
    """OpenAI 兼容上游：按最后一条用户消息分流 slow / flood / 正常。"""

    events: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) or b"{}"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {}
        messages = payload.get("messages") or []
        last = str((messages[-1] or {}).get("content") or "") if messages else ""
        text = "\n".join(str(item.get("content") or "") for item in messages)

        if "slow" in text:
            # 故意远大于超时阈值，保证「超时」用例里一定是超时先触发
            type(self).events.append({"branch": "slow", "chars": len(text)})
            time.sleep(10)
        else:
            branch = "flood" if "flood" in text else "normal"
            type(self).events.append({"branch": branch, "chars": len(text), "stream": bool(payload.get("stream"))})

        if payload.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            pieces = ["[mock] 正常回包"]
            if "flood" in text:
                # 单个增量就远超上限：不依赖到达速度，避免被超时先抢
                pieces = ["x" * 8192 for _ in range(5)]
            for piece in pieces:
                chunk = {"choices": [{"delta": {"content": piece}}]}
                try:
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                except (BrokenPipeError, ConnectionResetError):
                    return
            usage = {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 5}}
            try:
                self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
            except (BrokenPipeError, ConnectionResetError):
                return
            return

        reply = {"id": "chatcmpl-e2e", "choices": [{"index": 0, "message": {"role": "assistant", "content": "[mock] 非流式回包"}}],
                 "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}}
        body = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401
        return


class DedicatedRuntime(BaseHTTPRequestHandler):
    """假专属运行时：记录调用路径，返回固定回合。"""

    calls: list[str] = []

    def do_POST(self):  # noqa: N802
        type(self).calls.append(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.path.endswith("/sessions"):
            body = {"id": "ses_dedicated"}
        elif self.path.endswith("/turns"):
            body = {"reply": "[dedicated] 专属实例回包", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}}
        else:
            body = {}
        raw = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/healthz"):
            raw = json.dumps({"status": "ok", "kernel": "dedicated-mock"}).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):  # noqa: D401
        return


class Stack:
    """一套后端 + 运行时 + 模拟上游。"""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.data_dir = tmp / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = tmp / "ruopu.db"
        # 必须多线程：单线程 HTTPServer 会被「慢上游」占住，让后续请求排队，
        # 于是「输出超限」会被超时先抢走——这是测试脚手架的坑，不是被测逻辑的问题。
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        self.upstream_url = f"http://127.0.0.1:{self.upstream.server_address[1]}/v1"
        self.dedicated = ThreadingHTTPServer(("127.0.0.1", 0), DedicatedRuntime)
        threading.Thread(target=self.dedicated.serve_forever, daemon=True).start()
        self.dedicated_url = f"http://127.0.0.1:{self.dedicated.server_address[1]}"
        self.backend_port = free_port()
        self.runtime_port = free_port()
        self.backend: subprocess.Popen | None = None
        self.runtime: subprocess.Popen | None = None
        self.backend_log = (tmp / "backend.log").open("ab")
        self.runtime_log = (tmp / "runtime.log").open("ab")

    # ---- 后端
    def backend_env(self, *, dedicated_map: dict[str, str] | None = None) -> dict:
        env = dict(os.environ)
        env.update(
            {
                "DATABASE_URL": f"sqlite+pysqlite:///{self.db_path.as_posix()}",
                "RUOPU_DATA_DIR": str(self.data_dir),
                "SALES_MODE": "saas",
                "JWT_SECRET": "e2e-secret",
                "INTERNAL_SERVICE_TOKEN": INTERNAL_TOKEN,
                "LLM_BASE_URL": self.upstream_url,
                "LLM_API_KEY": "e2e-key",
                "LLM_MODEL": "mock-model",
                "RUNTIME_URL": f"http://127.0.0.1:{self.runtime_port}",
                "RUNTIME_DEDICATED_URLS": json.dumps(dedicated_map or {}),
                "TURN_STALE_SECONDS": "180",
            }
        )
        return env

    def start_backend(self, *, dedicated_map: dict[str, str] | None = None, wait: bool = True) -> None:
        self.backend = subprocess.Popen(
            [python_exe(), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(self.backend_port), "--log-level", "warning"],
            cwd=BACKEND,
            env=self.backend_env(dedicated_map=dedicated_map),
            stdout=self.backend_log,
            stderr=subprocess.STDOUT,
        )
        if wait:
            wait_ok(f"http://127.0.0.1:{self.backend_port}/api/health")

    def stop_backend(self) -> None:
        if self.backend and self.backend.poll() is None:
            self.backend.kill()
            self.backend.wait(timeout=15)
        self.backend = None

    # ---- 运行时
    def runtime_env(self, *, timeout_ms: int, max_bytes: int, max_concurrency: int = 2) -> dict:
        env = dict(os.environ)
        env.update(
            {
                "RUNTIME_PORT": str(self.runtime_port),
                "INTERNAL_SERVICE_TOKEN": INTERNAL_TOKEN,
                "MODEL_GATEWAY_URL": f"http://127.0.0.1:{self.backend_port}",
                "RUOPU_DATA_DIR": str(self.data_dir),
                "TURN_HEARTBEAT_MS": "300",
                "TENANT_MAX_CONCURRENCY": str(max_concurrency),
                "TURN_TIMEOUT_MS": str(timeout_ms),
                "TURN_MAX_OUTPUT_BYTES": str(max_bytes),
            }
        )
        return env

    def start_runtime(self, *, timeout_ms: int, max_bytes: int, max_concurrency: int = 2) -> None:
        self.runtime = subprocess.Popen(
            [node_exe(), "src/index.mjs"],
            cwd=RUNTIME,
            env=self.runtime_env(timeout_ms=timeout_ms, max_bytes=max_bytes, max_concurrency=max_concurrency),
            stdout=self.runtime_log,
            stderr=subprocess.STDOUT,
        )
        wait_ok(f"http://127.0.0.1:{self.runtime_port}/healthz",
                headers={"x-internal-token": INTERNAL_TOKEN})

    def kill_runtime(self) -> None:
        """强制终止（Windows 下等价 TerminateProcess，POSIX 下等价 SIGKILL）。"""

        if self.runtime and self.runtime.poll() is None:
            self.runtime.kill()
            self.runtime.wait(timeout=15)
        self.runtime = None

    def close(self) -> None:
        self.kill_runtime()
        self.stop_backend()
        self.upstream.shutdown()
        self.upstream.server_close()
        self.dedicated.shutdown()
        self.dedicated.server_close()
        self.backend_log.close()
        self.runtime_log.close()

    # ---- 业务快捷方法
    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.backend_port}"

    def register(self, tag: str) -> dict:
        status, payload = http(
            "POST",
            f"{self.base}/api/auth/register",
            body={"email": f"{tag}-{int(time.time()*1000)}@e2e.local", "password": "Passw0rd!",
                  "display_name": tag, "tenant_name": f"E2E {tag}"},
        )
        assert status == 200, f"注册失败 {status} {payload}"
        return payload

    def chat(self, token: str, title: str = "e2e") -> str:
        status, payload = http("POST", f"{self.base}/api/chat/sessions", token=token, body={"title": title})
        assert status == 200, f"建会话失败 {status} {payload}"
        return payload["id"]

    def send(self, token: str, chat_id: str, content: str):
        return http(
            "POST",
            f"{self.base}/api/chat/sessions/{chat_id}/messages",
            token=token,
            body={"content": content, "use_knowledge": False},
            timeout=40,
        )


def turns(stack: Stack, token: str) -> list[dict]:
    status, payload = http("GET", f"{stack.base}/api/runtime/turns?page=1&page_size=50", token=token)
    assert status == 200, payload
    return payload["items"]


def reconcile(stack: Stack, token: str, threshold: int = 1) -> dict:
    status, payload = http(
        "POST", f"{stack.base}/api/runtime/reconcile", token=token, body={"threshold_seconds": threshold}
    )
    assert status == 200, payload
    return payload


# ---------------------------------------------------------------- 第一组：崩溃恢复

def group_crash(stack: Stack) -> None:
    owner = stack.register("crash")
    token = owner["access_token"]

    # 1) 强杀 runtime：后端会回落到网关，因此这一轮不应变成「有提问没回复」
    chat_id = stack.chat(token, "runtime 被强杀")
    holder: dict = {}

    def run_slow() -> None:
        holder["result"] = stack.send(token, chat_id, "slow 这一轮会被强杀")

    worker = threading.Thread(target=run_slow, daemon=True)
    worker.start()
    time.sleep(1.0)
    stack.kill_runtime()
    worker.join(timeout=45)
    status, payload = holder.get("result", (0, "no-result"))
    row = turns(stack, token)[0]
    terminal = row["status"] in {"completed", "failed", "cancelled"}
    record(
        "crash",
        "强杀 runtime 后该回合不悬挂（降级或失败，均有终态）",
        terminal and status == 200,
        f"http={status} turn_status={row['status']} error={row['error'][:60]}",
    )

    stack.start_runtime(timeout_ms=60000, max_bytes=4194304)

    # 2) 杀后端：这才是真正的悬挂窗口，重启后应被启动/手动对账收敛
    chat_id2 = stack.chat(token, "后端在回合中被杀")
    holder2: dict = {}

    def run_slow2() -> None:
        try:
            holder2["result"] = stack.send(token, chat_id2, "slow 后端会中途消失")
        except Exception as exc:  # noqa: BLE001
            holder2["result"] = (0, str(exc))

    worker2 = threading.Thread(target=run_slow2, daemon=True)
    worker2.start()
    time.sleep(1.0)
    stack.stop_backend()
    worker2.join(timeout=45)
    stack.start_backend()

    time.sleep(1.6)  # 让心跳变旧，超过 1 秒阈值
    summary = reconcile(stack, token, threshold=1)
    rows = turns(stack, token)
    target = next((row for row in rows if row["session_id"] == chat_id2), None)
    record(
        "crash",
        "后端被杀后重启对账把悬挂回合收敛为 failed",
        bool(summary["reconciled"] >= 1 and target and target["status"] == "failed"),
        f"reconciled={summary['reconciled']} turn={target['status'] if target else 'missing'}",
    )
    record(
        "crash",
        "失败原因可读且与约定文案一致",
        bool(target and target["error"] == REASON),
        (target or {}).get("error", "")[:40],
    )

    status, events = http("GET", f"{stack.base}/api/chat/sessions/{chat_id2}/events?after_seq=0", token=token)
    failed = [item for item in events if item["role"] == "assistant" and item["status"] == "failed"]
    record(
        "crash",
        "前端 events 接口能拿到该失败消息与原因",
        status == 200 and bool(failed) and REASON in failed[0]["error"],
        f"http={status} failed_messages={len(failed)}",
    )

    # 3) 进行中的回合不被误判
    chat_id3 = stack.chat(token, "进行中")
    holder3: dict = {}

    def run_slow3() -> None:
        holder3["result"] = stack.send(token, chat_id3, "slow 正在执行的回合")

    worker3 = threading.Thread(target=run_slow3, daemon=True)
    worker3.start()
    time.sleep(1.2)
    summary2 = reconcile(stack, token, threshold=60)
    live = next((row for row in turns(stack, token) if row["session_id"] == chat_id3), None)
    record(
        "crash",
        "心跳新鲜的进行中回合不被对账误伤",
        summary2["reconciled"] == 0 and live is not None and live["status"] in {"running", "pending"},
        f"reconciled={summary2['reconciled']} status={live['status'] if live else 'missing'}",
    )
    worker3.join(timeout=45)


# ---------------------------------------------------------------- 第二组：公平与隔离

def group_fairness(stack: Stack) -> None:
    # 4) 同租户 3 个并发：第 3 个 429，另一租户正常
    tenant_a = stack.register("gate")
    tenant_b = stack.register("other")
    token_a, token_b = tenant_a["access_token"], tenant_b["access_token"]
    chat_a1 = stack.chat(token_a, "并发 1")
    chat_a2 = stack.chat(token_a, "并发 2")
    chat_a3 = stack.chat(token_a, "并发 3")
    chat_b = stack.chat(token_b, "另一租户")

    workers = []
    for chat_id in (chat_a1, chat_a2):
        thread = threading.Thread(target=stack.send, args=(token_a, chat_id, "slow 占住并发"), daemon=True)
        thread.start()
        workers.append(thread)
    time.sleep(1.0)

    status3, payload3 = stack.send(token_a, chat_a3, "第三个回合")
    code = payload3.get("error", {}).get("code") if isinstance(payload3, dict) else None
    detail = payload3.get("error", {}).get("detail") if isinstance(payload3, dict) else None
    record(
        "fairness",
        "同租户第 3 个并发回合返回 429 且带占用信息",
        status3 == 429 and code == "tenant_busy" and detail == {"active": 2, "limit": 2},
        f"http={status3} code={code} detail={detail}",
    )

    status_b, payload_b = stack.send(token_b, chat_b, "另一个租户的普通回合")
    record(
        "fairness",
        "一个租户触顶时另一租户仍正常",
        status_b == 200 and "[mock]" in str(payload_b.get("messages", [{}])[1].get("content", "")),
        f"http={status_b}",
    )
    for thread in workers:
        thread.join(timeout=45)

    # 5) 跨租户读取 404
    status_x, payload_x = http("GET", f"{stack.base}/api/chat/sessions/{chat_a1}", token=token_b)
    record(
        "fairness",
        "跨租户读取他人会话返回 404 而不是 403",
        status_x == 404 and payload_x.get("error", {}).get("code") == "not_found",
        f"http={status_x}",
    )

    # 6) 独享路由：先配专属地址
    tenant_d = stack.register("dedicated")
    token_d = tenant_d["access_token"]
    tenant_id = tenant_d["tenant"]["id"]
    http("PATCH", f"{stack.base}/api/admin/tenant", token=token_d, body={"is_dedicated": True})
    DedicatedRuntime.calls = []
    stack.stop_backend()
    stack.start_backend(dedicated_map={tenant_id: stack.dedicated_url})
    status_diag, diag = http("GET", f"{stack.base}/api/diagnostics/model", token=token_d)
    record(
        "fairness",
        "独享租户配置专属地址后诊断显示 dedicated",
        status_diag == 200 and diag["runtime_endpoint"]["source"] == "dedicated",
        f"source={diag.get('runtime_endpoint', {}).get('source')}",
    )
    chat_d = stack.chat(token_d, "独享")
    status_turn, payload_turn = stack.send(token_d, chat_d, "普通问题")
    record(
        "fairness",
        "独享租户的回合真的打到专属实例",
        status_turn == 200
        and payload_turn["runtime_endpoint"]["source"] == "dedicated"
        and any(path.endswith("/turns") for path in DedicatedRuntime.calls),
        f"http={status_turn} calls={len(DedicatedRuntime.calls)}",
    )

    # 7) 独享但未配地址：回落并显式标注
    stack.stop_backend()
    stack.start_backend(dedicated_map={})
    status_fb, diag_fb = http("GET", f"{stack.base}/api/diagnostics/model", token=token_d)
    note = diag_fb.get("runtime_endpoint", {}).get("note", "")
    record(
        "fairness",
        "独享未配专属实例时回落共享池并给出可读提示",
        status_fb == 200
        and diag_fb["runtime_endpoint"]["source"] == "fallback"
        and "未配置专属实例" in note
        and "回落共享池" in note,
        f"source={diag_fb.get('runtime_endpoint', {}).get('source')} note={note[:30]}",
    )

    # 8) 超时与输出上限需要更短的阈值：重启运行时
    stack.kill_runtime()
    # 超时阈值与字节上限解耦：4 秒足以让慢回合触发超时，又不妨碍单增量超限立即生效
    stack.start_runtime(timeout_ms=4000, max_bytes=500)

    tenant_t = stack.register("timeout")
    token_t = tenant_t["access_token"]
    chat_t = stack.chat(token_t, "超时")
    status_t, payload_t = stack.send(token_t, chat_t, "slow 会超时的回合")
    row_t = next(row for row in turns(stack, token_t) if row["session_id"] == chat_t)
    record(
        "fairness",
        "缩短超时后慢回合被判为 cancelled 且状态落库",
        status_t == 200 and payload_t.get("status") == "cancelled" and row_t["status"] == "cancelled",
        f"http={status_t} status={payload_t.get('status')} row={row_t['status']}",
    )

    tenant_o = stack.register("overflow")
    token_o = tenant_o["access_token"]
    chat_o = stack.chat(token_o, "超限")
    status_o, payload_o = stack.send(token_o, chat_o, "flood 大量输出")
    row_o = next(row for row in turns(stack, token_o) if row["session_id"] == chat_o)
    status_audit, audit_payload = http("GET", f"{stack.base}/api/audit?keyword=output_limit", token=token_o)
    audit_hit = [
        entry for entry in (audit_payload if isinstance(audit_payload, list) else [])
        if str(entry.get("action", "")).endswith("output_limit")
    ]
    record(
        "fairness",
        "输出超限回合被断开并标 failed，且写入审计",
        status_o == 200
        and payload_o.get("status") == "failed"
        and row_o["status"] == "failed"
        and status_audit == 200
        and bool(audit_hit),
        f"http={status_o} status={payload_o.get('status')} row={row_o['status']} audit={len(audit_hit)}",
    )


# ---------------------------------------------------------------- 入口

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", choices=["crash", "fairness", "all"], default="all")
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="ruopu-e2e-"))
    stack = Stack(tmp)
    try:
        stack.start_backend()
        stack.start_runtime(timeout_ms=60000, max_bytes=4194304)
        if args.group in {"crash", "all"}:
            group_crash(stack)
        if args.group in {"fairness", "all"}:
            if args.group == "fairness":
                stack.kill_runtime()
                stack.start_runtime(timeout_ms=60000, max_bytes=4194304)
            group_fairness(stack)
    finally:
        stack.close()

    failed = [item for item in RESULTS if not item[2]]
    print()
    print(f"总计 {len(RESULTS)} 项，通过 {len(RESULTS) - len(failed)} 项，失败 {len(failed)} 项")
    print(f"临时目录：{tmp}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
