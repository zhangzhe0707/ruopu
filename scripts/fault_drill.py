#!/usr/bin/env python3
"""故障演练：在已部署的容器拓扑上验证「坏了会怎样、能不能恢复」。

四类故障，每类都要求「可观测 + 有终态 + 能恢复」：
  1) 运行时重启       —— 会话不丢（共享 PostgreSQL），恢复后继续可用
  2) 后端重启         —— 令牌不失效（密钥来自 env），数据仍在
  3) 上游模型故障     —— 429/500 变成可读失败；连续失败熔断，熔断后不再打上游
  4) 数据库短暂不可用 —— 请求快速失败（不是挂死），恢复后自动可用

为什么必须打部署端口而不是 TestClient：故障语义与「连接怎么建、超时多长、
容器怎么重启」强相关，这些只在真实拓扑里才成立。

用法（在 WSL 里，栈已由 deploy_up.sh 起好）：
    python3 scripts/fault_drill.py            # 全量
    python3 scripts/fault_drill.py --only db  # 只跑某一组

退出码 0 表示全部通过。结果写 tmp/evidence/fault-drill.json。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env.deploy"
results: list[dict] = []


def env_get(key: str, default: str = "") -> str:
    if not ENV_FILE.is_file():
        return default
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return default


WEB_PORT = env_get("WEB_PORT", "3000")
BASE = f"http://127.0.0.1:{WEB_PORT}/api"
MOCK = f"http://127.0.0.1:{env_get('MOCK_LLM_PORT', '18101')}"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    str(ENV_FILE),
    "-f",
    str(ROOT / "deploy" / "docker-compose.yml"),
]


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append({"ok": bool(ok), "name": name, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def info(name: str, detail: str = "") -> None:
    results.append({"ok": True, "skip": True, "name": name, "detail": detail})
    print(f"[INFO] {name}" + (f" — {detail}" if detail else ""), flush=True)


def call(method: str, path: str, body=None, token: str = "", timeout: float = 60, base: str = "") -> tuple[int, object]:
    url = (base or BASE) + path
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw
    except Exception as exc:  # noqa: BLE001
        return 0, f"{exc.__class__.__name__}: {exc}"


def compose(*args: str, timeout: float = 180) -> subprocess.CompletedProcess:
    return subprocess.run([*COMPOSE, *args], capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def service_health(name: str) -> str:
    out = compose("ps", "--format", "{{.Service}} {{.Health}}").stdout
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0] == name:
            return parts[1] if len(parts) > 1 else ""
    return ""


def wait_health(name: str, want: str = "healthy", seconds: int = 90) -> bool:
    for _ in range(max(1, seconds // 3)):
        if service_health(name) == want:
            return True
        time.sleep(3)
    return False


def wait_api(seconds: int = 90) -> bool:
    for _ in range(max(1, seconds // 3)):
        code, _ = call("GET", "/health", timeout=20)
        if code == 200:
            return True
        time.sleep(3)
    return False


def new_tenant(tag: str) -> tuple[str, str]:
    email = f"drill-{tag}-{int(time.time())}@drill.test"
    code, body = call(
        "POST",
        "/auth/register",
        {"email": email, "password": "Passw0rd!drill", "display_name": "演练", "tenant_name": f"演练{tag}"},
    )
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"注册失败 http={code} {body}")
    return body["access_token"], body["tenant"]["id"]


def obtain_token() -> tuple[str, str]:
    """拿一个可用令牌：SaaS 自助开通，私有化用部署管理员登录。

    私有化形态关闭自助注册（403），演练脚本若只会注册，在最常见的交付形态上
    根本跑不起来——而「私有化 + PostgreSQL」恰恰是客户现场的真实拓扑。
    """

    code, health = call("GET", "/health")
    mode = health.get("sales_mode") if isinstance(health, dict) else ""
    if mode == "private":
        email = env_get("PRIVATE_OWNER_EMAIL")
        password = env_get("PRIVATE_OWNER_PASSWORD")
        if not (email and password):
            raise RuntimeError(
                "私有化形态需要 .env.deploy 里的 PRIVATE_OWNER_EMAIL / PRIVATE_OWNER_PASSWORD"
            )
        code, body = call("POST", "/auth/login", {"email": email, "password": password})
        if code != 200 or not isinstance(body, dict):
            raise RuntimeError(f"管理员登录失败 http={code} {body}")
        tenant = body.get("tenant") if isinstance(body.get("tenant"), dict) else {}
        return body["access_token"], tenant.get("id", "")
    return new_tenant("main")


def ask(token: str, chat_id: str, text: str, timeout: float = 130) -> tuple[int, object]:
    return call(
        "POST",
        f"/chat/sessions/{chat_id}/messages",
        {"content": text, "use_knowledge": False},
        token=token,
        timeout=timeout,
    )


def as_text(body: object) -> str:
    return body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)


def drill_runtime(token: str, chat_id: str, tag: str) -> None:
    print("\n== 故障 1/4：运行时重启 ==", flush=True)
    code, body = ask(token, chat_id, f"运行时重启前的一问 {tag}")
    check(code == 200 and isinstance(body, dict), "重启前对话可用", f"http={code} channel={(body or {}).get('channel') if isinstance(body, dict) else as_text(body)[:80]}")

    compose("restart", "agent-runtime", timeout=120)
    check(wait_health("agent-runtime"), "运行时重启后回到 healthy", f"health={service_health('agent-runtime')}")

    code, body = ask(token, chat_id, f"运行时重启后的一问 {tag}")
    check(code == 200 and isinstance(body, dict), "重启后同一会话仍可继续", f"http={code} channel={(body or {}).get('channel') if isinstance(body, dict) else as_text(body)[:80]}")

    code, detail = call("GET", f"/chat/sessions/{chat_id}", token=token)
    rounds = len([m for m in (detail.get("messages") or []) if m.get("role") == "assistant"]) if isinstance(detail, dict) else 0
    check(code == 200 and rounds >= 2, "会话历史跨重启保留", f"assistant 消息 {rounds} 条")


def drill_backend(token: str, chat_id: str) -> None:
    print("\n== 故障 2/4：后端重启 ==", flush=True)
    compose("restart", "backend", timeout=120)
    check(wait_api(120), "后端重启后健康检查恢复", "")

    code, _ = call("GET", "/auth/me", token=token)
    check(code == 200, "重启前签发的令牌仍然有效（密钥来自 env 而非进程内存）", f"http={code}")

    code, body = call("GET", "/chat/sessions", token=token)
    count = len(body) if isinstance(body, list) else -1
    check(code == 200 and count >= 1, "重启后仍能列出会话（数据在库里）", f"rows={count}")

    code, _ = call("GET", f"/chat/sessions/{chat_id}", token=token)
    check(code == 200, "重启后会话详情可读", f"http={code}")


def drill_upstream(token: str, chat_id: str) -> None:
    print("\n== 故障 3/4：上游模型故障（429 / 500 / 熔断）==", flush=True)
    code, _ = call(
        "PUT",
        "/admin/model-config",
        {
            "base_url": "http://mock-llm:18101/v1",
            "model": "mock-drill",
            "embedding_model": "",
            "api_key": "drill-key",
            "enabled": True,
        },
        token=token,
    )
    if not check(code == 200, "租户模型指向演练用替身上游", f"http={code}"):
        return

    code, body = ask(token, chat_id, "限流演练 [[fault:429]]")
    text = as_text(body)
    check(code in (200, 429, 502, 503), "429 场景返回了明确结果", f"http={code}")
    check("429" in text or "限流" in text, "失败原因里能读到 429 或限流", text[:160])

    code, detail = call("GET", f"/chat/sessions/{chat_id}", token=token)
    msgs = [m for m in (detail.get("messages") or []) if m.get("role") == "assistant"] if isinstance(detail, dict) else []
    last = msgs[-1] if msgs else {}
    check(last.get("status") in {"failed", "completed", "cancelled"}, "回合落到终态（无悬挂）", f"status={last.get('status')} error={str(last.get('error'))[:60]}")

    for _ in range(3):
        ask(token, chat_id, "错误演练 [[fault:500]]")
    code, breakers = call("GET", "/diagnostics/model/breakers", token=token)
    rows = breakers.get("breakers") if isinstance(breakers, dict) else breakers
    opened = [r for r in (rows or []) if isinstance(r, dict) and r.get("state") == "open"]
    check(code == 200 and bool(opened), "连续失败后熔断器打开", f"open={[(r.get('model_id'), r.get('failures')) for r in opened]}")

    before = call("GET", "/__stats", timeout=10, base=MOCK)
    hits_before = before[1].get("requests") if isinstance(before[1], dict) else None
    ask(token, chat_id, "熔断后的一问")
    after = call("GET", "/__stats", timeout=10, base=MOCK)
    hits_after = after[1].get("requests") if isinstance(after[1], dict) else None
    if isinstance(hits_before, int) and isinstance(hits_after, int):
        check(hits_after == hits_before, "熔断后不再打到上游", f"upstream requests {hits_before} → {hits_after}")
    else:
        info("上游命中数不可读，跳过熔断短路断言", as_text(before[1])[:80])

    call("POST", "/diagnostics/model/breakers/mock-drill/reset", {}, token=token)
    code, _ = call(
        "PUT",
        "/admin/model-config",
        {"base_url": "", "model": "", "embedding_model": "", "api_key_env": "", "enabled": False},
        token=token,
    )
    check(code == 200, "清空配置可回退到平台通道", f"http={code}")


def drill_db(token: str, chat_id: str) -> None:
    print("\n== 故障 4/4：数据库短暂不可用 ==", flush=True)
    # 先做一次成功探活（写入 1 秒成功缓存），随后立即暂停——2026-12-28 复测 P1：
    # 缓存窗口内数据库被冻结时，写请求不能带着「刚刚还健康」的旧结论穿过闸门。
    code, _ = call("GET", "/health", timeout=20)
    health_at = time.monotonic()
    check(code == 200, "数据库正常时健康检查 200（成功探活写入缓存）", f"http={code}")
    compose("pause", "postgres", timeout=60)
    paused_gap = time.monotonic() - health_at
    try:
        started = time.monotonic()
        code_window, _ = ask(token, chat_id, "缓存窗口内的一问", timeout=90)
        elapsed_window = time.monotonic() - started
        check(
            code_window == 503,
            "成功探活后 1 秒内暂停：写请求仍实时探活并返回 503（不复用成功缓存）",
            f"http={code_window} {elapsed_window:.1f}s gap={paused_gap:.2f}s",
        )
        check(elapsed_window < 20, "缓存窗口内业务请求同样快速失败", f"{elapsed_window:.1f}s")

        started = time.monotonic()
        code, _ = call("GET", "/health", timeout=90)
        elapsed = time.monotonic() - started
        check(code == 503, "数据库暂停时健康检查报 503（不再是 ok）", f"http={code} {elapsed:.1f}s")
        check(elapsed < 40, "失败属于快速失败而不是挂死", f"{elapsed:.1f}s")

        started = time.monotonic()
        code2, body2 = ask(token, chat_id, "数据库不可用演练", timeout=90)
        elapsed2 = time.monotonic() - started
        # 2026-12-28 复测：只断言「失败」不够——请求曾挂到客户端 90 秒超时，
        # 库恢复后那条请求继续跑完并占着会话 in-flight 锁，紧接着的重试撞 409。
        # 正确行为是闸门在几秒内返回 503，请求不进入业务、不占会话。
        check(
            code2 == 503,
            "数据库不可用时业务请求返回 503（快速失败，而非挂到客户端超时）",
            f"http={code2} {elapsed2:.1f}s",
        )
        check(elapsed2 < 20, "数据库不可用期间业务请求耗时在 20 秒内", f"{elapsed2:.1f}s")
    finally:
        compose("unpause", "postgres", timeout=60)

    # 恢复后不先刷新健康检查：失败结果不缓存，第一个请求必须直接成功
    started = time.monotonic()
    code, _ = ask(token, chat_id, "恢复后不刷新健康检查的一问", timeout=120)
    elapsed = time.monotonic() - started
    check(
        code == 200,
        "恢复后不刷新健康检查，首个请求即成功（失败结果不缓存）",
        f"http={code} {elapsed:.1f}s",
    )

    check(wait_api(120), "数据库恢复后健康检查自动回到 200", "")
    code, _ = ask(token, chat_id, "数据库恢复后的一问")
    check(code == 200, "恢复后可正常对话", f"http={code}")

    # 冻结期间的两条消息都没有写入历史（闸门拦在业务之前）
    code, detail = call("GET", f"/chat/sessions/{chat_id}", token=token)
    messages = detail.get("messages") if isinstance(detail, dict) else None
    users = [m.get("content") for m in (messages or []) if isinstance(m, dict) and m.get("role") == "user"]
    leaked = "缓存窗口内的一问" in users or "数据库不可用演练" in users
    check(code == 200 and not leaked, "冻结期间的消息未写入会话历史", f"user_messages={len(users)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ruopu 生产拓扑故障演练")
    parser.add_argument("--only", default="", help="runtime|backend|upstream|db")
    args = parser.parse_args()

    print(f"目标：{BASE}", flush=True)
    code, health = call("GET", "/health", timeout=20)
    if code != 200 or not isinstance(health, dict):
        print(f"[FAIL] 栈未就绪：http={code} {health}")
        return 1
    check(health.get("database", {}).get("dialect") == "postgresql", "运行在 PostgreSQL 上", str(health.get("database")))

    groups = args.only.split(",") if args.only else ["runtime", "backend", "upstream", "db"]
    tag = str(int(time.time()))
    token, _tenant = obtain_token()
    code, chat = call("POST", "/chat/sessions", {"title": f"故障演练 {tag}"}, token=token)
    if code != 200 or not isinstance(chat, dict):
        print(f"[FAIL] 建会话失败 http={code} {chat}")
        return 1
    chat_id = chat["id"]

    if "runtime" in groups:
        drill_runtime(token, chat_id, tag)
    if "backend" in groups:
        drill_backend(token, chat_id)
    if "upstream" in groups:
        drill_upstream(token, chat_id)
    if "db" in groups:
        drill_db(token, chat_id)

    passed = sum(1 for r in results if r["ok"] and not r.get("skip"))
    failed = sum(1 for r in results if not r["ok"])
    print(f"\n总计 {passed} 通过 / {failed} 失败", flush=True)
    out = ROOT / "tmp" / "evidence" / "fault-drill.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"passed": passed, "failed": failed, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
