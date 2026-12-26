"""沙箱执行器：从 stdin 读取 {language, code}，限时在子进程中执行，输出截断后回传。

分工：
- 隔离由容器提供（无网络、只读根、非 root、capability 全丢、内存/CPU/进程数限额）；
- 本脚本只负责「把代码跑起来并如实回报」：限时、截断、区分超时与异常退出。

为什么用子进程而不是直接 exec：
直接 exec 会让业务代码与执行器共享解释器，`sys.exit()`、`os._exit()`、段错误都会
把执行器一起带走，连「代码为什么会挂」这行输出都留不下。子进程崩溃后执行器仍能
回报退出码与已产生的输出。

为什么不做「白名单式」沙箱：
在容器已无网络、只读根、非 root 的前提下，再叠一层自研的 Python 级沙箱既挡不住
真正想逃逸的人，又会让正常脚本因为 import 受限而失败。这里选择把隔离放在容器层，
把诚实放在执行器层。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

MAX_OUTPUT = int(os.environ.get("SANDBOX_MAX_OUTPUT", "20000"))
TIMEOUT_SECONDS = float(os.environ.get("SANDBOX_TIMEOUT_SECONDS", "10"))

# 每种语言：脚本文件名 + 解释器启动参数
SPECS: dict[str, tuple[str, list[str]]] = {
    "python": ("code.py", [sys.executable, "-I", "-B"]),
    "node": ("code.mjs", ["node", "--no-warnings"]),
}


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    started = time.monotonic()
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        _emit({"ok": False, "error": f"请求不是合法 JSON：{exc}", "timed_out": False})
        return 2

    language = str(payload.get("language") or "python")
    code = str(payload.get("code") or "")
    spec = SPECS.get(language)
    if spec is None:
        _emit({"ok": False, "error": f"暂只支持 {', '.join(SPECS)}，收到 {language}"})
        return 2
    if not code.strip():
        _emit({"ok": False, "error": "代码为空"})
        return 2

    filename, command = spec
    # 工作目录用 /tmp 下的临时目录：根是只读的，唯一可写处是 tmpfs。
    with tempfile.TemporaryDirectory(prefix="sandbox-", dir="/tmp") as workdir:
        script = os.path.join(workdir, filename)
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(code)

        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": workdir,
            "TMPDIR": workdir,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            "NO_COLOR": "1",
        }
        timed_out = False
        try:
            completed = subprocess.run(
                [*command, script],
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                cwd=workdir,
                env=env,
                check=False,
            )
            stdout, stderr, code_rc = completed.stdout, completed.stderr, completed.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            code_rc = -1

    _emit(
        {
            "ok": (not timed_out) and code_rc == 0,
            "stdout": stdout[:MAX_OUTPUT],
            "stderr": stderr[:MAX_OUTPUT],
            "truncated": len(stdout) > MAX_OUTPUT or len(stderr) > MAX_OUTPUT,
            "exit_code": code_rc,
            "timed_out": timed_out,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "language": language,
            "timeout_seconds": TIMEOUT_SECONDS,
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
