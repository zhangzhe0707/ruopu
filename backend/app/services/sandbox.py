"""容器沙箱执行（FR-DEV-005）：隔离、限额、超时回收、日志脱敏、过期清理。

隔离由容器负责，不做自研的「Python 级沙箱」：
- `--network none`：沙箱内没有网络，脚本无法访问生产库、内网服务或外网；
- `--read-only` + 仅 `/tmp` 为 tmpfs：写不到宿主文件系统，沙箱数据不会进入生产；
- 非 root（镜像内 uid 10001）、`--cap-drop ALL`、`no-new-privileges`；
- 内存 / CPU / 进程数限额，超限由内核终止（退出码 137）。

诚实原则：
- 没有可用引擎时返回 `executed=false` 并说明原因，不伪装执行成功；
- 镜像缺失、引擎报错与「脚本自己报错」是三种不同结果，分别回报。

为什么 docker CLI 可能要走 WSL：本机 Docker 只装在这台机器的 WSL 发行版里，
Windows 侧没有 CLI。`SANDBOX_DOCKER_DISTRO` 非空时经 `wsl -d <distro> -- docker`
调用；为空时用 PATH 上的 docker。
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.tenant_context import cross_tenant
from app.models.admin_dev import SandboxRun

logger = logging.getLogger("ruopu.sandbox")

LANGUAGES = ("python", "node")
STATUSES = ("executed", "failed", "timeout", "not_started")
MAX_CODE_CHARS = 100_000
OUTPUT_LIMIT = 20_000

# 脱敏规则：沙箱脚本很容易把凭据打印出来（调试打印 env、打印请求头），
# 这些内容进日志与接口响应前必须替换掉。宁可多脱敏，不可漏。
SECRET_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{8,}"), r"\1 ***"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|secret|password|passwd|token)\b\s*[=:]\s*[\"']?([^\s,;\"']{4,})"
        ),
        r"\1=***",
    ),
)


def redact(text: str) -> tuple[str, int]:
    """替换疑似凭据，返回 (脱敏文本, 命中次数)。"""

    hits = 0
    result = text or ""
    for pattern, replacement in SECRET_PATTERNS:
        result, count = pattern.subn(replacement, result)
        hits += count
    return result, hits


@dataclass
class SandboxResult:
    language: str
    executed: bool
    status: str
    ok: bool = False
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    duration_ms: int = 0
    reason: str = ""
    image: str = ""
    truncated: bool = False
    timed_out: bool = False
    redacted: int = 0
    executor: str = "none"

    def as_dict(self) -> dict:
        return asdict(self)


def _docker_command() -> list[str] | None:
    """返回调用 docker 的命令前缀；找不到 CLI 时返回 None。"""

    distro = get_settings().sandbox_docker_distro
    if distro:
        return ["wsl", "-d", distro, "--", "docker"]
    binary = shutil.which("docker")
    return [binary] if binary else None


_AVAILABILITY: dict[str, object] = {"at": 0.0, "ok": False, "detail": ""}
_AVAILABILITY_TTL = 30.0


def availability(*, refresh: bool = False) -> tuple[bool, str]:
    """引擎是否可用（带缓存）。只探测守护进程，不探测镜像。"""

    settings = get_settings()
    if settings.sandbox_executor == "none":
        return False, "容器沙箱已按配置停用（SANDBOX_EXECUTOR=none）"

    now = time.monotonic()
    cached_at = float(_AVAILABILITY["at"])  # type: ignore[arg-type]
    if not refresh and now - cached_at < _AVAILABILITY_TTL:
        return bool(_AVAILABILITY["ok"]), str(_AVAILABILITY["detail"])

    command = _docker_command()
    if command is None:
        ok, detail = False, "未找到 docker CLI：容器沙箱不可用（未配置 SANDBOX_DOCKER_DISTRO 且 PATH 上无 docker）"
    else:
        try:
            completed = subprocess.run(
                [*command, "version", "--format", "{{.Server.Version}}"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if completed.returncode == 0 and completed.stdout.strip():
                ok = True
                detail = f"docker {completed.stdout.strip()}"
            else:
                ok = False
                detail = _first_line(completed.stderr or completed.stdout) or "docker 守护进程不可用"
        except FileNotFoundError:
            ok, detail = False, "docker CLI 不存在（WSL 发行版名可能写错）"
        except subprocess.TimeoutExpired:
            ok, detail = False, "探测 docker 守护进程超时"
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"探测 docker 失败：{exc.__class__.__name__}"

    _AVAILABILITY.update({"at": now, "ok": ok, "detail": detail})
    return ok, detail


def _first_line(text: str, limit: int = 240) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def _wsl_path(path: Path) -> str:
    """把 Windows 绝对路径转成 WSL 挂载路径（C:\\a\\b -> /mnt/c/a/b）。"""

    raw = str(path)
    drive = path.drive.rstrip(":")
    if not drive:
        return raw
    return f"/mnt/{drive.lower()}{raw[len(path.drive):].replace(chr(92), '/')}"


def _last_json(text: str) -> dict | None:
    """取最后一行可解析的 JSON 对象。容器可能先打印引擎警告，不能整段解析。"""

    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def _kill_container(name: str) -> None:
    command = _docker_command()
    if command is None:
        return
    try:
        subprocess.run([*command, "kill", name], capture_output=True, text=True, timeout=20)
        logger.warning("沙箱容器已强制回收：%s", name)
    except Exception:  # noqa: BLE001
        logger.exception("强制回收沙箱容器失败：%s", name)


def execute(language: str, code: str, *, timeout_seconds: int | None = None) -> SandboxResult:
    """在一次性容器里执行脚本。任何异常都转成结构化结果，不向调用方抛库外异常。"""

    settings = get_settings()
    language = (language or "python").strip().lower()
    code = str(code or "")
    label = language or "python"

    if language not in LANGUAGES:
        return SandboxResult(
            language=label,
            executed=False,
            status="not_started",
            reason=f"语言只能是 {'、'.join(LANGUAGES)}，收到 {language or '（空）'}",
        )
    if not code.strip():
        return SandboxResult(language=label, executed=False, status="not_started", reason="代码不能为空")
    if len(code) > MAX_CODE_CHARS:
        return SandboxResult(
            language=label,
            executed=False,
            status="not_started",
            reason=f"代码长度超过上限 {MAX_CODE_CHARS} 字符",
        )

    available, detail = availability()
    if not available:
        return SandboxResult(language=label, executed=False, status="not_started", reason=detail)

    command = _docker_command()
    if command is None:
        return SandboxResult(language=label, executed=False, status="not_started", reason="未找到 docker CLI")

    timeout_s = max(1, min(int(timeout_seconds or settings.sandbox_timeout_seconds), 60))
    name = "ruopu-sbx-" + uuid.uuid4().hex[:12]
    workdir = Path(tempfile.mkdtemp(prefix="ruopu-sbx-"))
    payload_path = workdir / "payload.json"
    payload_path.write_text(json.dumps({"language": language, "code": code}, ensure_ascii=False), encoding="utf-8")

    flags = [
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,size=16m,mode=1777",
        "--memory",
        settings.sandbox_memory,
        "--memory-swap",
        settings.sandbox_memory,
        "--cpus",
        settings.sandbox_cpus,
        "--pids-limit",
        "64",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "-e",
        f"SANDBOX_TIMEOUT_SECONDS={timeout_s}",
        "-e",
        f"SANDBOX_MAX_OUTPUT={OUTPUT_LIMIT}",
        "-i",
        settings.sandbox_image,
    ]

    started = time.monotonic()
    host_timeout = timeout_s + 15
    distro = settings.sandbox_docker_distro
    try:
        if distro:
            inner = (
                "docker "
                + " ".join(shlex.quote(part) for part in flags)
                + f" < {shlex.quote(_wsl_path(payload_path))}"
            )
            proc = subprocess.run(
                ["wsl", "-d", distro, "--", "bash", "-c", inner],
                capture_output=True,
                text=True,
                timeout=host_timeout,
            )
        else:
            with open(payload_path, "rb") as handle:
                proc = subprocess.run(
                    [*command, *flags],
                    stdin=handle,
                    capture_output=True,
                    text=True,
                    timeout=host_timeout,
                )
    except subprocess.TimeoutExpired:
        # 宿主侧超时只会在引擎本身卡住时发生（容器内部另有更短的超时）。
        # 不 kill 的话 --rm 不会自动回收，容器会一直占着限额。
        _kill_container(name)
        return SandboxResult(
            language=label,
            executed=True,
            status="timeout",
            timed_out=True,
            duration_ms=int((time.monotonic() - started) * 1000),
            image=settings.sandbox_image,
            executor="docker",
            reason=f"容器在宿主侧 {host_timeout} 秒内未返回，已强制回收",
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    parsed = _last_json(proc.stdout)
    if parsed is None:
        # 容器没跑起来（镜像缺失、引擎报错）与「脚本失败」是两件事，不能混为一谈。
        engine_error = _first_line(proc.stderr or proc.stdout) or "容器未返回结果"
        hint = ""
        if "No such image" in engine_error or "pull access denied" in engine_error:
            hint = f"；请先构建镜像：docker build -t {settings.sandbox_image} deploy/sandbox"
        return SandboxResult(
            language=label,
            executed=False,
            status="not_started",
            duration_ms=elapsed_ms,
            image=settings.sandbox_image,
            executor="docker",
            reason=f"容器未能启动：{engine_error}{hint}",
        )

    raw_out = str(parsed.get("stdout") or "")
    raw_err = str(parsed.get("stderr") or "")
    clean_out, hits_out = redact(raw_out)
    clean_err, hits_err = redact(raw_err)
    timed_out = bool(parsed.get("timed_out"))
    exit_code = parsed.get("exit_code")
    ok = bool(parsed.get("ok"))

    reason = ""
    if timed_out:
        reason = f"脚本执行超时（{timeout_s} 秒）已强制终止"
    elif exit_code == 137:
        reason = "进程被内核终止：超出内存限额或被强制 kill"
    elif isinstance(exit_code, int) and exit_code < 0:
        # 子进程被信号杀死时 Python 返回负值（-9 = SIGKILL，通常就是 OOM）。
        # 不解释这一层，调用方只会看到一个莫名其妙的负数。
        signal_no = -exit_code
        hint = "（SIGKILL：通常为内存超限）" if signal_no == 9 else ""
        reason = f"进程被信号 {signal_no} 终止{hint}"
    elif parsed.get("error"):
        reason = str(parsed["error"])[:300]

    return SandboxResult(
        language=label,
        executed=True,
        status="timeout" if timed_out else ("executed" if ok else "failed"),
        ok=ok,
        stdout=clean_out,
        stderr=clean_err,
        exit_code=int(exit_code) if isinstance(exit_code, int) else None,
        duration_ms=int(parsed.get("duration_ms") or elapsed_ms),
        reason=reason,
        image=settings.sandbox_image,
        truncated=bool(parsed.get("truncated")),
        timed_out=timed_out,
        redacted=hits_out + hits_err,
        executor="docker",
    )


def status() -> dict:
    """给界面与诊断用的引擎状态（不跑任何代码）。"""

    settings = get_settings()
    available, detail = availability()
    return {
        "executor": settings.sandbox_executor,
        "image": settings.sandbox_image,
        "distro": settings.sandbox_docker_distro,
        "available": available,
        "detail": detail,
        "timeout_seconds": settings.sandbox_timeout_seconds,
        "memory": settings.sandbox_memory,
        "cpus": settings.sandbox_cpus,
        "languages": list(LANGUAGES),
        "isolation": {
            "network": "none",
            "rootfs": "read-only（仅 /tmp 为 tmpfs）",
            "user": "非 root（uid 10001）",
            "capabilities": "ALL 丢弃",
            "limits": f"内存 {settings.sandbox_memory} / CPU {settings.sandbox_cpus} / 进程 64",
        },
    }


@cross_tenant
def purge_expired(session: Session, *, days: int | None = None) -> int:
    """清理过期的沙箱运行记录（FR-DEV-005「测试数据过期清理」）。"""

    settings = get_settings()
    keep = int(days if days is not None else settings.sandbox_retention_days)
    if keep <= 0:
        return 0
    # 保留期清理是全局任务（无租户维度）。开启 RLS 后，未注入租户的 DELETE
    # 会「成功执行但影响 0 行」——既不报错也不清理，记录会无限期留存。
    # 这里显式进入系统作用域，让语义与单库模式一致。
    from app.core.tenant_context import in_system_scope, system_scope

    if settings.rls_enabled and not in_system_scope(session):
        with system_scope(session, "sandbox.purge"):
            return purge_expired(session, days=keep)
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=keep)
    result = session.execute(delete(SandboxRun).where(SandboxRun.created_at < cutoff))
    session.flush()
    purged = int(result.rowcount or 0)
    if purged:
        logger.info("已清理过期沙箱记录 %s 条（保留 %s 天）", purged, keep)
    return purged
