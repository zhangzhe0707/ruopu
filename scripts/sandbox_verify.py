#!/usr/bin/env python
"""在真实 Docker 上核验沙箱：隔离、限额、超时回收、脱敏、无残留。

为什么单独成脚本而不是 pytest：
这些断言需要真的起容器（几秒一个、依赖本机 Docker 与镜像）。放进离线用例集，
没有 Docker 的机器会全红，有 Docker 的机器又会拖慢每次回归。这里做成可复跑的
验收脚本，结果落 tmp/evidence/。

用法（在 ruopu 目录）：
    SANDBOX_DOCKER_DISTRO=UbuntuZ SANDBOX_IMAGE=ruopu-sandbox:0.1.0 \
      .venv/Scripts/python.exe scripts/sandbox_verify.py

退出码 0 表示全部通过。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import sandbox as sandbox_service  # noqa: E402

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def docker(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    from app.services.sandbox import _docker_command  # noqa: PLC0415

    command = _docker_command() or ["docker"]
    return subprocess.run([*command, *args], capture_output=True, text=True, timeout=timeout)


def main() -> int:
    available, detail = sandbox_service.availability(refresh=True)
    check(available, "沙箱引擎可用", detail)
    if not available:
        print(json.dumps({"total": len(results), "passed": 0}, ensure_ascii=False))
        return 1

    status = sandbox_service.status()
    image = status["image"]
    inspect = docker("image", "inspect", image, "--format", "{{.Id}}")
    check(inspect.returncode == 0, "镜像已就绪", inspect.stdout.strip()[:19] or inspect.stderr.strip()[:120])
    if inspect.returncode != 0:
        return 1

    # 1) 基本执行
    run = sandbox_service.execute("python", "print(1+1)")
    check(run.executed and run.ok and run.stdout.strip() == "2", "python 脚本执行", f"stdout={run.stdout.strip()!r} status={run.status}")
    check(run.exit_code == 0, "退出码为 0", f"exit={run.exit_code}")

    node = sandbox_service.execute("node", "console.log('node-ok')")
    check(node.executed and node.ok and node.stdout.strip() == "node-ok", "node 脚本执行", f"stdout={node.stdout.strip()!r}")

    # 2) 网络隔离
    net = sandbox_service.execute(
        "python",
        "import socket\n"
        "for host, port in (('1.1.1.1', 53), ('127.0.0.1', 8080)):\n"
        "    try:\n"
        "        socket.create_connection((host, port), timeout=3)\n"
        "        print('REACHED', host, port)\n"
        "    except OSError as exc:\n"
        "        print('BLOCKED', host, port, type(exc).__name__)\n",
    )
    check(
        net.executed and "REACHED" not in net.stdout and net.stdout.count("BLOCKED") == 2,
        "无网络：外网与宿主端口都不可达",
        net.stdout.replace("\n", " | ").strip()[:160],
    )

    # 3) 只读根文件系统
    ro = sandbox_service.execute(
        "python",
        "for path in ('/etc/hostname', '/sandbox/runner.py'):\n"
        "    try:\n"
        "        open(path, 'a').write('x')\n"
        "        print('WROTE', path)\n"
        "    except OSError as exc:\n"
        "        print('DENIED', path, type(exc).__name__)\n",
    )
    check(
        ro.executed and "WROTE" not in ro.stdout and ro.stdout.count("DENIED") == 2,
        "根文件系统只读：/etc 与 /sandbox 不可写",
        ro.stdout.replace("\n", " | ").strip()[:160],
    )

    # 4) 沙箱数据不跨次留存（每次一个一次性容器）
    first = sandbox_service.execute("python", "open('/tmp/persist.txt','w').write('secret'); print('written')")
    second = sandbox_service.execute(
        "python",
        "import os; print('LEAKED' if os.path.exists('/tmp/persist.txt') else 'CLEAN')",
    )
    check(
        first.ok and second.ok and "CLEAN" in second.stdout,
        "一次性容器：上次写入的文件不会留到下一次",
        f"first={first.stdout.strip()!r} second={second.stdout.strip()!r}",
    )

    # 5) 内存限额（容器 256m，申请 600m）
    mem = sandbox_service.execute("python", "x = bytearray(600 * 1024 * 1024); print('ALLOCATED')")
    # 子进程被内核 SIGKILL 时退出码是 -9（Python 用负信号表示）；Docker 层可能报 137。
    oom = (not mem.ok) and ("ALLOCATED" not in mem.stdout) and (
        mem.exit_code in (137, 1, -9) or "MemoryError" in mem.stderr or "MemoryError" in mem.stdout
    )
    check(
        bool(oom),
        "内存限额生效：超量申请被拒",
        f"exit={mem.exit_code} status={mem.status} reason={mem.reason[:50]}",
    )

    # 6) 超时与强制回收
    slow = sandbox_service.execute("python", "while True: pass", timeout_seconds=3)
    check(
        slow.status == "timeout" and slow.timed_out,
        "超时被识别为 timeout 且有明确原因",
        f"status={slow.status} reason={slow.reason[:60]}",
    )
    leftover = docker("ps", "-a", "--filter", "name=ruopu-sbx-", "--format", "{{.Names}}")
    check(leftover.stdout.strip() == "", "无残留容器", leftover.stdout.strip()[:120] or "clean")

    # 7) 输出上限
    big = sandbox_service.execute("python", "print('x' * 40000)")
    check(
        big.executed and len(big.stdout) <= sandbox_service.OUTPUT_LIMIT,
        "输出被截断到上限",
        f"chars={len(big.stdout)} truncated={big.truncated}",
    )

    # 8) 日志脱敏
    secret = sandbox_service.execute(
        "python",
        "print('key=sk-abcdefgh12345678')\n"
        "print('password=hunter2000')\n"
        "print('Authorization: Bearer abcdefgh12345678')\n",
    )
    check(
        secret.executed and secret.redacted >= 3 and "hunter2000" not in secret.stdout,
        "输出中的凭据被脱敏",
        f"redacted={secret.redacted} stdout={secret.stdout.replace(chr(10), ' | ').strip()[:120]}",
    )

    # 9) 限额参数确实进入容器（读 cgroup 而不是信参数）
    cgroup = sandbox_service.execute(
        "python",
        "import pathlib\n"
        "for p in ('/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory/memory.limit_in_bytes'):\n"
        "    f = pathlib.Path(p)\n"
        "    if f.exists():\n"
        "        print('LIMIT', f.read_text().strip())\n"
        "        break\n"
        "else:\n"
        "    print('NO-CGROUP')\n",
    )
    check(
        "LIMIT" in cgroup.stdout and "NO-CGROUP" not in cgroup.stdout,
        "容器内可读到内存上限（限额不是纸面参数）",
        cgroup.stdout.strip()[:120],
    )

    passed = sum(1 for ok, _, _ in results if ok)
    print(f"\n总计 {passed}/{len(results)} 通过")
    print(json.dumps({"total": len(results), "passed": passed}, ensure_ascii=False))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
