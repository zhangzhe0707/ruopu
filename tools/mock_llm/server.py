#!/usr/bin/env python
"""本地模型替身：OpenAI 兼容的上游，仅用于自测。

边界说明：这是**替身**，不是真实模型。它存在的目的只有一个——让模型网关、
NDJSON 转换、配额与计费这些真实代码路径可以在离线环境里被反复验证。
真实模型的质量、计费与限流行为不在本替身的证明范围内。

契约：
    GET  /health                    健康检查
    GET  /__stats                   调用与故障计数（用于断言与复现）
    POST /v1/chat/completions       支持 stream=true（SSE 增量）与 stream=false
    POST /v1/embeddings             确定性向量（默认 64 维）

故障注入（二选一）：
    - 请求头 X-Mock-Fault: 429|500|timeout|malformed|empty|slow
    - 或最后一条用户消息里包含 [[fault:429]] 之类的标记

输出确定性：同一份 messages 必然得到同一段回复文本与同一指纹。

独立运行：
    python tools/mock_llm/server.py --port 18080
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

FAULTS = ("429", "500", "timeout", "malformed", "empty", "slow")
DEFAULT_DIM = 64
TIMEOUT_SLEEP_SECONDS = 20.0
SLOW_SLEEP_SECONDS = 2.0

_lock = threading.Lock()
_stats: dict[str, Any] = {"requests": 0, "faults": {}}


def _bump(key: str) -> None:
    with _lock:
        _stats["requests"] += 1
        if key:
            _stats["faults"][key] = int(_stats["faults"].get(key, 0)) + 1


def _fingerprint(messages: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        [{"role": item.get("role", ""), "content": item.get("content", "")} for item in messages],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def _reply_text(messages: list[dict[str, Any]]) -> str:
    fingerprint = _fingerprint(messages)
    last_user = ""
    for item in reversed(messages):
        if item.get("role") == "user":
            last_user = str(item.get("content") or "")
            break
    return (
        f"[mock] 收到 {len(messages)} 条消息，最后一条用户输入 {len(last_user)} 字符，"
        f"指纹 {fingerprint}。"
    )


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _embedding(text: str, dim: int) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    values = []
    for index in range(dim):
        byte = digest[index % len(digest)]
        values.append((byte / 255.0) * 2 - 1)
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [round(value / norm, 6) for value in values]


def _detect_fault(header: str | None, messages: list[dict[str, Any]]) -> str:
    if header and header.strip() in FAULTS:
        return header.strip()
    for item in reversed(messages):
        content = str(item.get("content") or "")
        for name in FAULTS:
            if f"[[fault:{name}]]" in content:
                return name
    return ""


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "RuopuMockLLM/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - 静默，避免污染测试日志
        return

    # ---------------------------------------------------------------- 基础
    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = {}
        return payload if isinstance(payload, dict) else {}

    # ---------------------------------------------------------------- 路由
    def do_GET(self) -> None:  # noqa: N802 - http.server 约定
        if self.path.startswith("/health"):
            self._json(200, {"status": "ok", "service": "mock-llm"})
            return
        if self.path.startswith("/__stats"):
            with _lock:
                self._json(200, dict(_stats))
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802 - http.server 约定
        payload = self._read_json()
        messages = payload.get("messages") or []
        if not isinstance(messages, list):
            messages = []
        fault = _detect_fault(self.headers.get("x-mock-fault"), messages)
        _bump(fault)

        if self.path.startswith("/v1/embeddings"):
            self._handle_embeddings(payload)
            return
        if self.path.startswith("/v1/chat/completions"):
            self._handle_chat(payload, messages, fault)
            return
        self._json(404, {"error": {"message": "not found"}})

    # ---------------------------------------------------------------- 故障
    def _apply_fault(self, fault: str) -> bool:
        """返回 True 表示故障已处理，调用方应当直接返回。"""

        if fault == "429":
            self._json(429, {"error": {"message": "mock rate limit", "type": "rate_limit"}})
            return True
        if fault == "500":
            self._json(500, {"error": {"message": "mock upstream failure", "type": "server_error"}})
            return True
        if fault == "timeout":
            time.sleep(TIMEOUT_SLEEP_SECONDS)
            self._json(200, {"choices": [{"message": {"role": "assistant", "content": "late"}}]})
            return True
        if fault == "malformed":
            body = b'{"choices": [ this is not json'
            self.send_response(200)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return True
        if fault == "slow":
            time.sleep(SLOW_SLEEP_SECONDS)
        return False

    # ---------------------------------------------------------------- 对话
    def _handle_chat(self, payload: dict[str, Any], messages: list[dict[str, Any]], fault: str) -> None:
        if self._apply_fault(fault):
            return
        if fault == "empty":
            self._json(
                200,
                {
                    "id": "mock-empty",
                    "model": payload.get("model") or "mock-model",
                    "choices": [],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                },
            )
            return

        reply = "" if fault == "empty" else _reply_text(messages)
        prompt_tokens = sum(_tokens(str(item.get("content") or "")) for item in messages)
        completion_tokens = _tokens(reply)

        if payload.get("stream"):
            self._stream_chat(payload, reply, prompt_tokens, completion_tokens)
            return

        self._json(
            200,
            {
                "id": "mock-completion",
                "object": "chat.completion",
                "model": payload.get("model") or "mock-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
            },
        )

    def _stream_chat(
        self,
        payload: dict[str, Any],
        reply: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> None:
        self.send_response(200)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()

        model = payload.get("model") or "mock-model"

        def emit(chunk: dict[str, Any]) -> None:
            line = f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")
            self.wfile.write(line)
            self.wfile.flush()

        try:
            for index in range(0, len(reply), 16):
                emit(
                    {
                        "id": "mock-stream",
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [{"index": 0, "delta": {"content": reply[index : index + 16]}}],
                    }
                )
            emit(
                {
                    "id": "mock-stream",
                    "object": "chat.completion.chunk",
                    "model": model,
                    "choices": [],
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": prompt_tokens + completion_tokens,
                    },
                }
            )
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------------------------------------------------------------- 嵌入
    def _handle_embeddings(self, payload: dict[str, Any]) -> None:
        raw = payload.get("input")
        texts = raw if isinstance(raw, list) else [raw] if isinstance(raw, str) else []
        dim = int(payload.get("dimensions") or DEFAULT_DIM)
        data = [
            {"object": "embedding", "index": index, "embedding": _embedding(str(text), dim)}
            for index, text in enumerate(texts)
        ]
        self._json(
            200,
            {
                "object": "list",
                "model": payload.get("model") or "mock-embed",
                "data": data,
                "usage": {"prompt_tokens": sum(_tokens(str(text)) for text in texts), "total_tokens": 0},
            },
        )


def start_server(port: int = 0, host: str = "127.0.0.1") -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    """在后台线程启动替身，返回 (server, thread, base_url)。port=0 表示自动分配。"""

    server = ThreadingHTTPServer((host, port), MockHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="mock-llm", daemon=True)
    thread.start()
    base_url = f"http://{host}:{server.server_address[1]}"
    return server, thread, base_url


def main() -> None:
    parser = argparse.ArgumentParser(description="Ruopu 本地模型替身")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    server, _thread, base_url = start_server(args.port, args.host)
    print(f"mock-llm listening on {base_url}", flush=True)
    print(f"  base_url for LLM_BASE_URL: {base_url}/v1", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
