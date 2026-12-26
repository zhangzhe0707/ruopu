#!/usr/bin/env python3
"""黄金用例集执行器。

它做的事只有三件：读 `golden/cases.json`、按能力域顺序执行、把「红了意味着
什么坏了」和证据一起落盘。不再造一套测试——每条用例都指向已有的自动化锚点，
这样断言只有一处维护，不会出现「单测改了、黄金用例还是旧口径」。

三种分层：
  core   离线可跑：后端用例、运行时用例、前端单测与静态审计、98 条 FR 判定。
  live   需要已部署实例或外部依赖：PostgreSQL、Docker、OCR、Dex、真实浏览器。
  model  需要真实模型通道：探活、金标准跑分、重排 A/B。

判定口径（刻意保守）：
  - 退出码 0 且解析到的通过数 >= `min_passed` → PASS；
  - 退出码 0 但一条都没通过（例如全是 skip）→ SKIP，不算通过；
  - 非 0 → FAIL；
  - live/model 的前置依赖不可达 → BLOCKED，不算失败也不算通过。

用法：
  python scripts/golden_suite.py                 # core 全量
  python scripts/golden_suite.py --tier all      # core + live + model
  python scripts/golden_suite.py --domain 知识与检索
  python scripts/golden_suite.py --id G-KB-04
  python scripts/golden_suite.py --list
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "golden" / "cases.json"
OUT_DIR = ROOT / "tmp" / "evidence"
HEALTH = "http://127.0.0.1:3000/api/health"

TIERS = {"core": ["core"], "live": ["live"], "model": ["model"], "all": ["core", "live", "model"]}

# 通过数：pytest/vitest 的 "N passed"、node:test 的 "# pass N"（Node 22+ 输出 ℹ）、
# 探针脚本的 "汇总：16/16 通过" 与 "N/N 通过"
COUNTERS = (
    re.compile(r"(\d+)\s+passed"),
    re.compile(r"(?:#|ℹ)\s*pass\s+(\d+)"),
    re.compile(r"(\d+)\s*/\s*\d+\s*(?:通过|passed|PASS)"),
)


def node_bin() -> str:
    found = shutil.which("node")
    if found:
        return found
    fallback = Path.home() / ".elo" / "runtimes" / "elo-runtime" / "dependencies" / "node" / "node.exe"
    return str(fallback)


def shell_path(path: str) -> str:
    """Windows 绝对路径转成 bash 认得的 POSIX 路径。

    用例命令用 `bash -lc` 执行，而 `sys.executable` 在 Windows 上是
    `D:\\AI_Project\\...\\python.exe`——bash 会把它当命令名找不到（退出码 127）。
    优先用 cygpath（Git Bash 自带），没有就按盘符手工换算。
    """

    if os.name != "nt":
        return path
    try:
        out = subprocess.run(["cygpath", "-u", path], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (FileNotFoundError, subprocess.SubprocessError):
        pass
    drive, rest = os.path.splitdrive(path)
    return "/" + drive.rstrip(":").lower() + rest.replace("\\", "/")


def bash_bin() -> str:
    """找到 Git Bash，而不是 System32 里那个 WSL 的 bash。

    直接调 `bash` 会命中 `C:\\Windows\\System32\\bash.exe`（WSL），它把
    `/d/AI_Project/...` 当成 WSL 内路径，结果所有命令都是 127。Git Bash 与
    cygpath 同目录，用它的位置反推最可靠。
    """

    override = os.environ.get("GOLDEN_BASH")
    if override and Path(override).exists():
        return override
    if os.name != "nt":
        return "bash"
    cygpath = shutil.which("cygpath")
    if cygpath:
        candidate = Path(cygpath).with_name("bash.exe")
        if candidate.exists():
            return str(candidate)
    for candidate in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
        if Path(candidate).exists():
            return candidate
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        return found
    raise RuntimeError("找不到 Git Bash：请设置 GOLDEN_BASH 指向 bash.exe")


def http_ok(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def tcp_ok(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def preflight(requires: list[str]) -> str:
    """返回不可达的原因；空串表示可以执行。"""

    if "stack" in requires and not http_ok(HEALTH):
        return "实例未就绪：http://127.0.0.1:3000/api/health 不通"
    if "postgres" in requires and not tcp_ok("127.0.0.1", 5433):
        return "PostgreSQL 未就绪：127.0.0.1:5433 不可连"
    if "dex" in requires and not http_ok("http://127.0.0.1:5556/dex/.well-known/openid-configuration"):
        return "Dex 未就绪：5556 的 discovery 不可读"
    if "runtime-x2" in requires and not (tcp_ok("127.0.0.1", 8091) and tcp_ok("127.0.0.1", 8092)):
        return "双分片运行时未就绪：8091/8092"
    if "model" in requires and not health_flag("llm_configured"):
        return "模型通道未配置：/api/health 的 llm_configured=false"
    if "eval-set" in requires and not (ROOT / "eval-sets" / "enterprise-policy-gold-120.jsonl").is_file():
        return "金标准集缺失：eval-sets/enterprise-policy-gold-120.jsonl"
    if "docker" in requires and not _cached("docker", lambda: wsl_ok("docker info >/dev/null 2>&1")):
        return "Docker 不可用：WSL UbuntuZ 内 docker info 失败"
    if "ocr" in requires and not _cached("ocr", lambda: wsl_ok("command -v tesseract >/dev/null")):
        return "OCR 不可用：WSL UbuntuZ 内没有 tesseract"
    return ""


_CACHE: dict[str, bool] = {}


def _cached(key: str, probe) -> bool:
    if key not in _CACHE:
        _CACHE[key] = bool(probe())
    return _CACHE[key]


def health_flag(name: str) -> bool:
    """读 /api/health 的布尔字段（例如 llm_configured）。"""

    try:
        with urllib.request.urlopen(HEALTH, timeout=3) as response:
            payload = json.loads(response.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return bool(payload.get(name))


def wsl_ok(script: str, distro: str = "UbuntuZ", timeout: float = 25.0) -> bool:
    """在 WSL 里跑一条探测命令；没有 WSL（非 Windows）时视为不可用。"""

    if os.name != "nt":
        return False
    try:
        proc = subprocess.run(
            ["wsl", "-d", distro, "-e", "bash", "-lc", script],
            capture_output=True,
            timeout=timeout,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.SubprocessError):
        return False


def count_passed(output: str) -> int | None:
    best: int | None = None
    for pattern in COUNTERS:
        for match in pattern.finditer(output):
            value = int(match.group(1))
            best = value if best is None else max(best, value)
    return best


def run_case(case: dict, env: dict[str, str], bash: str) -> dict:
    command = case["command"].replace("{PY}", shell_path(sys.executable)).replace("{NODE}", shell_path(node_bin()))
    started = time.time()
    try:
        proc = subprocess.run(
            [bash, "-lc", command],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=case.get("timeout", 600),
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        partial = (exc.stdout or "") + (exc.stderr or "")
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", "replace")
        output, code = partial + f"\n[timeout] 超过 {case.get('timeout', 600)} 秒", 124
    elapsed = time.time() - started

    passed = count_passed(output)
    floor = int(case.get("min_passed", 0))
    if code == 0:
        if floor > 0 and (passed is None or passed < floor):
            status = "SKIP" if (passed or 0) == 0 else "FAIL"
            reason = f"通过数 {passed} < 期望 {floor}" if passed is not None else "未解析到通过数"
        else:
            status, reason = "PASS", ""
    else:
        status, reason = "FAIL", f"退出码 {code}"

    return {
        "id": case["id"],
        "domain": case["domain"],
        "title": case["title"],
        "priority": case["priority"],
        "tier": case["tier"],
        "status": status,
        "reason": reason,
        "passed": passed,
        "min_passed": floor,
        "seconds": round(elapsed, 1),
        "tail": "\n".join(output.strip().splitlines()[-40:]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="执行 Ruopu 黄金用例集")
    parser.add_argument("--tier", default="core", choices=sorted(TIERS))
    parser.add_argument("--id", action="append", default=[], help="只跑指定编号（可重复）")
    parser.add_argument("--domain", default="", help="只跑指定能力域")
    parser.add_argument("--list", action="store_true", help="只列出用例，不执行")
    parser.add_argument("--fail-fast", action="store_true")
    parser.add_argument("--json-out", default=str(OUT_DIR / "golden-run.json"))
    args = parser.parse_args()

    spec = json.loads(CASES.read_text(encoding="utf-8"))
    tiers = set(TIERS[args.tier])
    selected = [c for c in spec["cases"] if c["tier"] in tiers]
    if args.id:
        wanted = {value.upper() for value in args.id}
        selected = [c for c in selected if c["id"].upper() in wanted]
    if args.domain:
        selected = [c for c in selected if args.domain in c["domain"]]

    if args.list:
        for case in selected:
            print(f"{case['id']:<12} {case['tier']:<6} {case['priority']:<3} {case['domain']:<8} {case['title']}")
        print(f"\n共 {len(selected)} 条")
        return 0

    if not selected:
        print("没有匹配的用例。用 --list 查看全部编号。")
        return 2

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # pytest 的 --basetemp 要求父目录存在；用例统一落在 tmp/golden/ 下
    (ROOT / "tmp" / "golden").mkdir(parents=True, exist_ok=True)
    if args.tier == "core":
        # 离线用例不得读取本机 .env：真实凭据在盘上时会导致用例打真实上游
        env["RUOPU_SKIP_ENV_FILES"] = "1"
    bash = bash_bin()

    print(f"黄金用例集：{len(selected)} 条（tier={args.tier}）\n")
    results: list[dict] = []
    started_all = time.time()

    for index, case in enumerate(selected, start=1):
        blocked = preflight(case.get("requires", []))
        if blocked:
            results.append({
                "id": case["id"], "domain": case["domain"], "title": case["title"],
                "priority": case["priority"], "tier": case["tier"], "status": "BLOCKED",
                "reason": blocked, "passed": None, "min_passed": case.get("min_passed", 0),
                "seconds": 0.0, "tail": "",
            })
            print(f"[{index:>2}/{len(selected)}] {case['id']:<12} BLOCKED  {blocked}")
            continue

        print(f"[{index:>2}/{len(selected)}] {case['id']:<12} 运行中… {case['title']}", flush=True)
        result = run_case(case, env, bash)
        results.append(result)
        extra = f"（{result['passed']} 项）" if result["passed"] is not None else ""
        print(
            f"[{index:>2}/{len(selected)}] {case['id']:<12} {result['status']:<7} "
            f"{result['seconds']:>6.1f}s {extra}"
            + (f" {result['reason']}" if result["reason"] else ""),
            flush=True,
        )
        if args.fail_fast and result["status"] == "FAIL":
            print("\n--fail-fast：遇到失败即停止。")
            break

    total = time.time() - started_all
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = [r for r in results if r["status"] == "FAIL"]
    skipped = [r for r in results if r["status"] == "SKIP"]
    blocked = [r for r in results if r["status"] == "BLOCKED"]

    print("\n================ 能力域汇总 ================")
    domains: dict[str, list[dict]] = {}
    for row in results:
        domains.setdefault(row["domain"], []).append(row)
    for domain, rows in domains.items():
        ok = sum(1 for r in rows if r["status"] == "PASS")
        print(f"  {domain:<10} {ok}/{len(rows)} 通过")

    print("\n================ 结果 ================")
    print(f"  通过 {passed} / {len(results)}，失败 {len(failed)}，跳过 {len(skipped)}，阻塞 {len(blocked)}，耗时 {total:.1f}s")
    for row in failed:
        print(f"  FAIL {row['id']} {row['title']} — {row['reason']}")
        for line in row["tail"].splitlines()[-8:]:
            print(f"       {line}")
    for row in skipped:
        print(f"  SKIP {row['id']} {row['title']} — {row['reason']}")
    for row in blocked:
        print(f"  BLOCKED {row['id']} {row['title']} — {row['reason']}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "tier": args.tier,
        "total": len(results),
        "passed": passed,
        "failed": len(failed),
        "skipped": len(skipped),
        "blocked": len(blocked),
        "seconds": round(total, 1),
        "cases": results,
    }
    Path(args.json_out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细：{args.json_out}")

    if failed:
        return 1
    if blocked and not passed:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
