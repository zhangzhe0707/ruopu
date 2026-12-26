#!/usr/bin/env python3
"""FDE 实施 CLI：把部署引擎、验收脚本与实施台账串成一条可交付的命令行链路。

设计约束（都是现场条件逼出来的）：
  - 只用标准库：客户机上常常没有可用的 pip 源，装不上任何第三方依赖。
  - stdout 只出单个 JSON 对象，人读的进度走 stderr —— 工作台要能直接解析。
  - 退出码固定：0 成功 / 2 参数错 / 3 前置不满足 / 4 执行失败 / 5 校验失败。
  - 密钥不回显：*_PASSWORD / *_KEY / *TOKEN / *SECRET 一律打码，日志里也不留原文。

用法：python3 tools/fde/fde.py <命令> [选项]，见 `--help` 与 tools/fde/README.md。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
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
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

EXIT_OK = 0
EXIT_ARG = 2
EXIT_PRECOND = 3
EXIT_EXEC = 4
EXIT_VERIFY = 5

STAGES = ["preflight", "artifacts", "data", "app", "edge", "verify"]
STAGE_TITLES = {
    "preflight": "预检",
    "artifacts": "制品就绪",
    "data": "数据层",
    "app": "应用层",
    "edge": "入口层",
    "verify": "验证",
}
DEFAULT_PORTS = {
    "WEB_PORT": 3000,
    "OPS_PORT": 3001,
    "TLS_PORT": 8443,
    "TLS_OPS_PORT": 8444,
    "HTTP_REDIRECT_PORT": 8088,
    "MOCK_LLM_PORT": 18101,
}

# 覆盖 *_PASSWORD / *_KEY / *TOKEN / *SECRET，等号或冒号后面整段打码。
SECRET_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
)


class CliError(Exception):
    """带退出码的业务错误。"""

    def __init__(self, exit_code: int, message: str, detail: dict | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.message = message
        self.detail = detail or {}


def redact(text: str) -> str:
    """把密钥值打码；用于日志、回显与证据包清单。"""
    return SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", str(text))


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value
    return values


def find_root(explicit: str | None) -> Path:
    """定位仓库根：显式 --root > FDE_ROOT > 从当前目录向上找 scripts/deploy_up.sh。"""
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not (root / "scripts" / "deploy_up.sh").exists():
            raise CliError(EXIT_PRECOND, f"{root} 不是 Ruopu 仓库（缺 scripts/deploy_up.sh）")
        return root
    env_root = os.environ.get("FDE_ROOT")
    if env_root:
        return find_root(env_root)
    here = Path.cwd().resolve()
    for candidate in [here, *here.parents]:
        if (candidate / "scripts" / "deploy_up.sh").exists():
            return candidate
    raise CliError(EXIT_PRECOND, "找不到仓库根；用 --root 指定，或设置 FDE_ROOT")


def base_dir(explicit: str | None) -> Path:
    """渲染类命令只需要一个基准目录，不要求它是完整仓库。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    return find_root(None)


def load_project(path_arg: str | None) -> dict:
    if not path_arg:
        return {}
    path = Path(path_arg).expanduser()
    if path.is_dir():
        path = path / "fde-project.json"
    if not path.exists():
        raise CliError(EXIT_PRECOND, f"实施项目文件不存在：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CliError(EXIT_PRECOND, f"实施项目文件不是合法 JSON：{exc}") from exc


def resolve_token(args) -> tuple[str, str]:
    """返回 (token, api_base)。令牌来源：--token > FDE_TOKEN > 项目文件里的 token_file。"""
    api = getattr(args, "api", "") or os.environ.get("FDE_API", "")
    token = getattr(args, "token", "") or os.environ.get("FDE_TOKEN", "")
    project = load_project(getattr(args, "project", None))
    if project:
        api = api or project.get("api_base", "")
        if not token:
            token_file = project.get("token_file")
            if token_file:
                candidate = Path(token_file).expanduser()
                if not candidate.is_absolute():
                    candidate = Path(project.get("_dir", ".")) / candidate
                if candidate.exists():
                    token = candidate.read_text(encoding="utf-8").strip()
    return token, api.rstrip("/")


def api_call(api: str, path: str, token: str, payload: dict | None = None, method: str = "POST", timeout: float = 15.0):
    url = f"{api}{path}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=body, method=method)
    request.add_header("content-type", "application/json")
    if token:
        request.add_header("X-FDE-Token", token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
            return response.status, (json.loads(text) if text.strip() else {})
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return exc.code, {"error": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CliError(EXIT_EXEC, f"连不上工作台 {url}：{exc}") from exc


# ---------------------------------------------------------------------------
# init / plan
# ---------------------------------------------------------------------------


def cmd_init(args) -> tuple[dict, int]:
    target = Path(args.dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    project_file = target / "fde-project.json"
    if project_file.exists() and not args.force:
        raise CliError(EXIT_PRECOND, f"实施项目已存在：{project_file}（要重建加 --force）")

    env_template = target / "env.template"
    if not env_template.exists():
        env_template.write_text(
            "# FDE 实施环境模板：部署时由 `fde.py render` 渲染成 .env.deploy\n"
            "SALES_MODE=${SALES_MODE:-private}\n"
            "SERVER_NAME=${SERVER_NAME:-localhost}\n"
            "WEB_PORT=${WEB_PORT:-3000}\n"
            "TLS_PORT=${TLS_PORT:-8443}\n"
            "HTTP_REDIRECT_PORT=${HTTP_REDIRECT_PORT:-8088}\n"
            "ALLOW_STUB=${ALLOW_STUB:-0}\n"
            "LLM_BASE_URL=${LLM_BASE_URL:-}\n"
            "LLM_MODEL=${LLM_MODEL:-}\n"
            "LLM_API_KEY=${LLM_API_KEY:-}\n",
            encoding="utf-8",
        )

    token_note = ""
    if args.token:
        token_path = target / ".fde-token"
        token_path.write_text(args.token.strip() + "\n", encoding="utf-8")
        try:
            token_path.chmod(0o600)
        except OSError:
            pass
        token_note = token_path.name

    manifest = {
        "code": args.code,
        "customer_name": args.name or args.code,
        "mode": args.mode,
        "api_base": (args.api or "").rstrip("/"),
        "created_at": utc_now(),
        "stages": STAGES,
        "token_file": token_note,
        # 交付门禁：默认关闭，现场导入金标准集后把 enabled 改成 true 才算交付。
        "gates": {
            "eval": {
                "enabled": False,
                "set": "",
                "baseline": "last",
                "retrieval_only": False,
                "top_k": 5,
                "min": dict(EVAL_GATE_DEFAULTS),
            }
        },
    }
    project_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "evidence").mkdir(exist_ok=True)
    (target / "logs").mkdir(exist_ok=True)

    # 两件事最容易在实施中丢掉：客户到底确认了什么、后来改了什么。
    # 用模板把这两件事固定成文件，台账检查项才有东西可对。
    templates = {
        "requirement.md": (
            f"# 需求确认单 · {args.code}\n\n"
            "## 1. 现状（客户原话）\n\n## 2. 目标（可验证）\n\n"
            "## 3. 范围（含明确排除项）\n\n## 4. 验收口径（谁、用什么数据、达到什么算通过）\n\n"
            "## 5. 5 Why 记录\n\n| 层级 | 问题 | 客户回答 |\n| --- | --- | --- |\n"
            "| 1 表面 | | |\n| 2 量化 | | |\n| 3 根因 | | |\n| 4 影响 | | |\n| 5 期望 | | |\n\n"
            "## 6. 客户确认\n\n- 确认人：\n- 日期：\n"
        ),
        "change-log.md": (
            "# 变更记录\n\n"
            "| 日期 | 变更内容 | 影响评估 | 处置（延期 / 砍范围） | 客户确认 |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| | | | | |\n"
        ),
    }
    written = ["fde-project.json", "env.template"]
    for name, body in templates.items():
        path = target / name
        if not path.exists() or args.force:
            path.write_text(body, encoding="utf-8")
        written.append(name)

    first_cmd = f"python3 tools/fde/fde.py preflight --root <RUOPU_ROOT> --env {target}/.env.deploy"
    return (
        {
            "dir": str(target),
            "project": manifest,
            "files": [*written, *([".fde-token"] if token_note else [])],
            "next_commands": [first_cmd, "python3 tools/fde/fde.py deploy --root <RUOPU_ROOT>"],
        },
        EXIT_OK,
    )


PLAN_STAGE_RE = re.compile(r"^\[(\d+)/(\d+)\]\s+([a-z]+)（(.+)）$")


def parse_plan(text: str) -> list[dict]:
    """把引擎 `--plan` 的人类可读输出解析成结构化阶段表。"""
    stages: list[dict] = []
    current: dict | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        match = PLAN_STAGE_RE.match(line.strip())
        if match:
            current = {
                "index": int(match.group(1)),
                "total": int(match.group(2)),
                "stage": match.group(3),
                "title": match.group(4),
                "preconditions": "",
                "artifacts": "",
                "fingerprint": "",
                "last_status": "",
                "will_skip": False,
            }
            stages.append(current)
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped.startswith("前置："):
            current["preconditions"] = stripped[len("前置："):]
        elif stripped.startswith("产物："):
            current["artifacts"] = stripped[len("产物："):]
        elif stripped.startswith("指纹："):
            body = stripped[len("指纹："):]
            current["will_skip"] = "resume 会跳过" in body
            body = body.split("（")[0].strip()
            parts = body.split("上次：")
            current["fingerprint"] = parts[0].strip()
            current["last_status"] = parts[1].strip() if len(parts) > 1 else ""
    return stages


def cmd_plan(args) -> tuple[dict, int]:
    root = find_root(args.root)
    proc = subprocess.run(
        ["bash", str(root / "scripts" / "deploy_up.sh"), "--plan"],
        cwd=str(root), capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise CliError(EXIT_EXEC, "引擎 --plan 执行失败", {"stderr": redact(proc.stderr)[-500:]})
    stages = parse_plan(proc.stdout)
    if not stages:
        raise CliError(EXIT_EXEC, "无法解析引擎 --plan 输出", {"stdout": proc.stdout[:300]})
    return ({"mode": "private" if "--saas" not in (args.passthrough or []) else "saas", "stages": stages,
             "next": ["deploy --resume  # 从失败阶段继续", "deploy --from <stage>"]}, EXIT_OK)


# ---------------------------------------------------------------------------
# preflight：主机、资源、端口、时钟、模型端点
# ---------------------------------------------------------------------------


def _read_os_release() -> dict[str, str]:
    data: dict[str, str] = {}
    path = Path("/etc/os-release")
    if not path.exists():
        return data
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in raw:
            key, _, value = raw.partition("=")
            data[key.strip()] = value.strip().strip('"')
    return data


def _os_family(os_id: str, os_like: str) -> str:
    blob = f"{os_id} {os_like}".lower()
    for family, needles in (
        ("kylin", ("kylin",)),
        ("uniontech", ("uniontech", "deepin", "uos")),
        ("openeuler", ("openeuler", "euler")),
        ("rhel", ("centos", "rhel", "fedora", "asianux")),
        ("debian", ("debian", "ubuntu")),
    ):
        if any(needle in blob for needle in needles):
            return family
    return "linux"


def _mem_mb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(int(line.split()[1]) / 1024)
    except OSError:
        pass
    return 0


def _port_busy(port: int, timeout: float = 0.4) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _project_published_ports() -> set[int]:
    """本项目 compose 栈已发布的端口：它们"被占用"是正常的，不是风险。"""
    try:
        proc = subprocess.run(
            ["docker", "ps", "--filter", "label=com.docker.compose.project=ruopu",
             "--format", "{{.Ports}}"],
            capture_output=True, text=True, timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    return {int(match) for match in re.findall(r":(\d+)->", proc.stdout or "")}


def _clock_skew(url: str) -> int | None:
    try:
        request = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(request, timeout=4) as response:
            header = response.headers.get("Date")
    except Exception:  # noqa: BLE001 - 任何网络问题都只表示"测不出来"
        return None
    if not header:
        return None
    try:
        remote = parsedate_to_datetime(header)
    except (TypeError, ValueError):
        return None
    return int((remote - datetime.now(timezone.utc)).total_seconds())


def _tcp_reachable(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def cmd_preflight(args) -> tuple[dict, int]:
    root = find_root(args.root)
    env_path = Path(args.env).expanduser() if args.env else root / ".env.deploy"
    env = parse_env_file(env_path)
    checks: list[dict] = []

    def add(check_id: str, status: str, detail: str) -> None:
        checks.append({"id": check_id, "status": status, "detail": detail})

    osr = _read_os_release()
    family = _os_family(osr.get("ID", ""), osr.get("ID_LIKE", ""))
    add("os", "PASS", f"{osr.get('PRETTY_NAME', 'unknown')}（family={family}）")
    add("kernel", "PASS", os.uname().release)
    cgroup = "v2" if Path("/sys/fs/cgroup/cgroup.controllers").exists() else "v1"
    add("cgroup", "PASS" if cgroup == "v2" else "WARN", cgroup)

    mem = _mem_mb()
    add("memory", "PASS" if mem >= 3800 else "WARN", f"{mem}MB（建议 ≥3800MB）")
    try:
        free_gb = int(shutil.disk_usage(str(root)).free / (1024 ** 3))
    except OSError:
        free_gb = 0
    add("disk", "PASS" if free_gb >= 10 else "WARN", f"{free_gb}GB 可用（建议 ≥10GB）")
    add("timezone", "PASS", os.environ.get("TZ") or time.tzname[0])

    skew = _clock_skew(env.get("LLM_BASE_URL") or "https://api.deepseek.com")
    if skew is None:
        add("clock", "WARN", "无法与外部时间源比对（离线或代理不可达）")
    else:
        add("clock", "PASS" if abs(skew) <= 300 else "WARN", f"偏差 {skew}s（建议 |偏差| ≤300s）")

    docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"],
                            capture_output=True, text=True)
    if docker.returncode != 0:
        add("docker", "FAIL", "Docker 不可用：先安装并启动 Docker Engine")
    else:
        add("docker", "PASS", docker.stdout.strip())
        compose = subprocess.run(["docker", "compose", "version", "--short"], capture_output=True, text=True)
        add("compose", "PASS" if compose.returncode == 0 else "FAIL",
            compose.stdout.strip() if compose.returncode == 0 else "缺 compose v2 插件")

    groups = subprocess.run(["id", "-nG"], capture_output=True, text=True).stdout.split()
    add("docker_group", "PASS" if "docker" in groups or os.geteuid() == 0 else "WARN",
        "当前用户在 docker 组" if "docker" in groups else "不在 docker 组（可能需要 sudo 或加组）")

    own_ports = _project_published_ports()
    for key, default in DEFAULT_PORTS.items():
        port = int(env.get(key) or default)
        busy = _port_busy(port)
        if not busy:
            add(f"port:{key}", "PASS", f"{port} 可用")
        elif port in own_ports:
            add(f"port:{key}", "PASS", f"{port} 由本项目容器占用（正常，重跑不会挪端口）")
        else:
            add(f"port:{key}", "WARN", f"{port} 被其他进程占用（部署时自动避让）")

    model_url = env.get("LLM_BASE_URL", "")
    if not model_url:
        add("model_endpoint", "WARN", "未配置 LLM_BASE_URL（只能用 --allow-stub 安装）")
    else:
        host = re.sub(r"^https?://", "", model_url).split("/")[0]
        name, _, port_text = host.partition(":")
        port = int(port_text or (443 if model_url.startswith("https") else 80))
        add("model_endpoint", "PASS" if _tcp_reachable(name, port) else "WARN",
            f"{name}:{port} {'可达' if _tcp_reachable(name, port) else '不可达'}")

    failures = [c for c in checks if c["status"] == "FAIL"]
    code = EXIT_PRECOND if failures else EXIT_OK
    return ({"env": str(env_path), "checks": checks,
             "summary": {"pass": sum(c["status"] == "PASS" for c in checks),
                         "warn": sum(c["status"] == "WARN" for c in checks),
                         "fail": len(failures)}}, code)


# ---------------------------------------------------------------------------
# render
# ---------------------------------------------------------------------------


PLACEHOLDER_RE = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def render_text(template: str, values: dict[str, str]) -> tuple[str, list[str]]:
    used: list[str] = []

    def replace(match: re.Match) -> str:
        key, default = match.group(1), match.group(2)
        used.append(key)
        return values.get(key, default if default is not None else "")

    return PLACEHOLDER_RE.sub(replace, template), used


def cmd_render(args) -> tuple[dict, int]:
    root = base_dir(args.root)
    template_path = Path(args.template).expanduser()
    if not template_path.is_absolute():
        template_path = root / template_path
    if not template_path.exists():
        raise CliError(EXIT_PRECOND, f"模板不存在：{template_path}")
    values = dict(os.environ)
    if args.env and Path(args.env).exists():
        values.update(parse_env_file(Path(args.env)))
    for item in args.set or []:
        if "=" not in item:
            raise CliError(EXIT_ARG, f"--set 需要 K=V 形式：{item}")
        key, _, value = item.partition("=")
        values[key] = value
    rendered, used = render_text(template_path.read_text(encoding="utf-8"), values)
    out = Path(args.out).expanduser()
    if not out.is_absolute():
        out = root / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rendered, encoding="utf-8")
    try:
        out.chmod(0o600)
    except OSError:
        pass
    preview = {
        key: ("***" if SECRET_RE.match(f"{key}=x") else values.get(key, ""))
        for key in sorted(set(used))
    }
    return ({"out": str(out), "keys": sorted(set(used)), "preview": preview,
             "sha256": sha256_file(out)}, EXIT_OK)


# ---------------------------------------------------------------------------
# deploy / upgrade
# ---------------------------------------------------------------------------


def _stream(cmd: list[str], cwd: Path, log_path: Path) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, bufsize=1)
        assert process.stdout is not None
        for line in process.stdout:
            clean = redact(line.rstrip("\n"))
            log.write(clean + "\n")
            print(clean, file=sys.stderr)
        return process.wait()


def _latest_run(root: Path) -> Path | None:
    marker = root / "fde" / "state" / "latest-run"
    if marker.exists():
        candidate = root / "fde" / "state" / "runs" / marker.read_text(encoding="utf-8").strip()
        if candidate.exists():
            return candidate
    runs = sorted((root / "fde" / "state" / "runs").glob("*")) if (root / "fde" / "state" / "runs").exists() else []
    return runs[-1] if runs else None


def read_journal(run_dir: Path | None) -> list[dict]:
    if run_dir is None:
        return []
    path = run_dir / "journal.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def journal_to_events(run_id: str, rows: list[dict]) -> list[dict]:
    events = []
    for row in rows:
        events.append({
            "event_id": f"{run_id}-{row.get('stage')}-{row.get('status')}",
            "stage": row.get("stage", ""),
            "status": row.get("status", ""),
            "attempt": 1 if row.get("status") != "failed" else 2,
            "duration_ms": int(row.get("duration_ms") or 0),
            "blocker": row.get("blocker", ""),
            "occurred_at_ms": int(time.time() * 1000),
        })
    return events


def _deploy_flags(args) -> list[str]:
    # 不同子命令支持的开关不一样（upgrade 没有 --from/--resume），统一按"有就用"读取。
    def has(name: str) -> bool:
        return bool(getattr(args, name, None))

    flags: list[str] = []
    if getattr(args, "mode", "private") == "saas":
        flags.append("--saas")
    if has("skip_build"):
        flags.append("--skip-build")
    if has("offline"):
        flags.extend(["--offline"])
    if has("allow_stub"):
        flags.append("--allow-stub")
    if has("from_stage"):
        flags.append(f"--from={args.from_stage}")
    if has("resume"):
        flags.append("--resume")
    if has("rollback"):
        flags.append(f"--rollback={args.rollback}")
    if has("data_host"):
        flags.append(f"--data-host={args.data_host}")
    if has("proxy"):
        flags.append(f"--proxy={args.proxy}")
    return flags


def exit_for(rc: int) -> int:
    """引擎的退出码本来就符合 0/2/3/4/5 约定，原样透传比一律压成 4 更有用。"""
    return rc if rc in (EXIT_OK, EXIT_ARG, EXIT_PRECOND, EXIT_EXEC, EXIT_VERIFY) else EXIT_EXEC


def _upload_run(api: str, token: str, run_dir: Path | None, kind: str, mode: str,
                exit_code: int, summary: str) -> dict:
    status, created = api_call(api, "/fde/runs", token, {
        "kind": kind,
        "mode": mode,
        "host_profile": {},
        "summary": summary[:500],
    })
    if status not in (200, 201):
        raise CliError(EXIT_EXEC, f"创建工作台运行记录失败（HTTP {status}）", {"detail": created})
    run_id = created.get("run", {}).get("id") or created.get("id")
    rows = read_journal(run_dir)
    events = journal_to_events(run_dir.name if run_dir else "local", rows)
    for start in range(0, len(events), 100):
        api_call(api, f"/fde/runs/{run_id}/events", token, {"events": events[start:start + 100]})
    report = (run_dir / "report.md") if run_dir else None
    api_call(api, f"/fde/runs/{run_id}/finish", token, {
        "status": "succeeded" if exit_code == 0 else "failed",
        "exit_code": exit_code,
        "summary": summary[:500],
        "report_path": str(report) if report else "",
    })
    return {"run_id": run_id, "events": len(events)}


def cmd_deploy(args) -> tuple[dict, int]:
    root = find_root(args.root)
    log_path = root / "fde" / "logs" / f"deploy-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.log"
    cmd = ["bash", str(root / "scripts" / "deploy_up.sh"), *_deploy_flags(args)]
    print(f"[fde] {' '.join(cmd)}", file=sys.stderr)
    code = _stream(cmd, root, log_path)
    run_dir = _latest_run(root)
    rows = read_journal(run_dir)
    failed = next((row for row in rows if row.get("status") == "failed"), None)
    result = {
        "exit_code": code,
        "run_id": run_dir.name if run_dir else "",
        "log": str(log_path),
        "stages": [{k: row.get(k) for k in ("stage", "status", "exit_code", "duration_ms", "blocker")} for row in rows],
        "failed_stage": (failed or {}).get("stage", ""),
    }
    token, api = resolve_token(args)
    if token and api:
        try:
            result["upload"] = _upload_run(api, token, run_dir, "install", args.mode, code,
                                           result.get("failed_stage", "") or "install")
        except CliError as exc:
            result["upload"] = {"mode": "offline", "reason": exc.message}
            result["hint"] = "断网：用 fde.py report --offline 生成证据包，回工作台后导入"
    return (result, exit_for(code))


def cmd_upgrade(args) -> tuple[dict, int]:
    root = find_root(args.root)
    log_path = root / "fde" / "logs" / f"upgrade-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.log"
    cmd = ["bash", str(root / "scripts" / "deploy_up.sh"), "--upgrade", f"--version={args.version}", *_deploy_flags(args)]
    print(f"[fde] {' '.join(cmd)}", file=sys.stderr)
    code = _stream(cmd, root, log_path)
    run_dir = _latest_run(root)
    return ({"exit_code": code, "run_id": run_dir.name if run_dir else "", "log": str(log_path),
             "version_to": args.version,
             "stages": [{k: row.get(k) for k in ("stage", "status", "duration_ms")} for row in read_journal(run_dir)]},
            exit_for(code))


# ---------------------------------------------------------------------------
# accept
# ---------------------------------------------------------------------------


SMOKE_TOTAL_RE = re.compile(r"总计\s+(\d+)\s+PASS\s*/\s*(\d+)\s+FAIL\s*/\s*(\d+)\s+SKIP")


def parse_smoke(text: str) -> dict:
    summary = {"pass": 0, "fail": 0, "skip": 0}
    match = SMOKE_TOTAL_RE.search(text)
    if match:
        summary = {"pass": int(match.group(1)), "fail": int(match.group(2)), "skip": int(match.group(3))}
    items = []
    for line in text.splitlines():
        stripped = line.strip()
        item = re.match(r"^\[(PASS|FAIL|SKIP)\]\s+(.+?)(?:\s+—\s+(.*))?$", stripped)
        if item:
            items.append({"status": item.group(1), "name": item.group(2), "detail": item.group(3) or ""})
    return {"summary": summary, "items": items}


def cmd_accept(args) -> tuple[dict, int]:
    root = find_root(args.root)
    env_path = Path(args.env).expanduser() if args.env else root / ".env.deploy"
    if not env_path.exists():
        raise CliError(EXIT_PRECOND, f"缺少部署配置：{env_path}（先 deploy）")
    env = parse_env_file(env_path)
    smoke = root / "scripts" / "deploy_smoke.py"
    if not smoke.exists():
        raise CliError(EXIT_PRECOND, f"缺少验收脚本：{smoke}")
    mode = env.get("SALES_MODE", "private")
    live = "0" if (not env.get("LLM_BASE_URL") or env.get("ALLOW_STUB") == "1") else "1"
    smoke_env = dict(os.environ)
    smoke_env.update({
        "SMOKE_API": f"http://127.0.0.1:{env.get('WEB_PORT', '3000')}/api",
        "SMOKE_TLS_API": f"https://127.0.0.1:{env.get('TLS_PORT', '8443')}/api",
        "SMOKE_OPS_API": f"http://127.0.0.1:{env.get('OPS_PORT', '3001')}/api",
        "SMOKE_SALES_MODE": mode,
        "SMOKE_OWNER_EMAIL": env.get("PRIVATE_OWNER_EMAIL", ""),
        "SMOKE_OWNER_PASSWORD": env.get("PRIVATE_OWNER_PASSWORD", ""),
        "SMOKE_OPERATOR_EMAIL": env.get("PLATFORM_OPERATOR_EMAIL", ""),
        "SMOKE_OPERATOR_PASSWORD": env.get("PLATFORM_OPERATOR_PASSWORD", ""),
        "SMOKE_EXPECT_LIVE": live,
    })
    proc = subprocess.run([sys.executable, str(smoke)], cwd=str(root), env=smoke_env,
                          capture_output=True, text=True)
    parsed = parse_smoke(proc.stdout)
    out_dir = root / "tmp" / "evidence" / f"accept-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {"summary": parsed["summary"], "items": parsed["items"], "mode": mode,
               "live_model": live == "1", "captured_at": utc_now()}
    failed = parsed["summary"]["fail"] > 0 or proc.returncode != 0

    # 评测门禁默认关闭：没有金标准集的客户不该因为「没跑评测」而无法验收。
    # --eval 或 fde-project.json 的 gates.eval.enabled 显式打开后才参与判定。
    project: dict = {}
    try:
        project = load_project(args.project)
    except CliError:
        project = {}
    gates = ((project.get("gates") or {}).get("eval") or {}) if isinstance(project, dict) else {}
    if args.eval or gates.get("enabled"):
        try:
            payload["eval"] = evaluate_eval_gate(
                root=root, env=env, api=resolve_api_root(args, env),
                email=args.email or env.get("PRIVATE_OWNER_EMAIL", ""),
                password=args.password or env.get("PRIVATE_OWNER_PASSWORD", ""),
                set_name=args.eval_set or gates.get("set") or "",
                baseline=gates.get("baseline", "last"),
                with_answer=not gates.get("retrieval_only", False),
                top_k=int(gates.get("top_k", 5)),
                thresholds={**EVAL_GATE_DEFAULTS, **(gates.get("min") or {})},
            )
            if not payload["eval"]["gate"]["passed"]:
                failed = True
        except CliError as exc:
            # 评测没跑成与评测不达标是两件事，但都不能算通过；原因原样保留。
            payload["eval"] = {"error": exc.message, "exit_code": exc.exit_code}
            failed = True

    (out_dir / "acceptance.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return ({"acceptance": str(out_dir / "acceptance.json"), **payload}, EXIT_VERIFY if failed else EXIT_OK)


# ---------------------------------------------------------------------------
# report：上报或生成证据包
# ---------------------------------------------------------------------------


def _collect_evidence(run_dir: Path, root: Path, dest: Path) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in ("journal.jsonl", "events.jsonl", "report.md", "report.json", "meta.txt"):
        source = run_dir / name
        if source.exists():
            target = dest / name
            shutil.copy2(source, target)
            copied.append(target)
    logs = run_dir / "logs"
    if logs.exists():
        target_dir = dest / "logs"
        target_dir.mkdir(exist_ok=True)
        for log_file in sorted(logs.glob("*.log")):
            target = target_dir / log_file.name
            target.write_text(redact(log_file.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
            copied.append(target)
    for extra in (root / "fde" / "state" / "fde.host.json", root / "fde" / "state" / "port-map.json"):
        if extra.exists():
            target = dest / extra.name
            shutil.copy2(extra, target)
            copied.append(target)
    return copied


def build_package(run_dir: Path, root: Path, dest: Path, project: dict) -> dict:
    files = _collect_evidence(run_dir, root, dest)
    entries = []
    for path in files:
        entries.append({
            "path": str(path.relative_to(dest)),
            "sha256": sha256_file(path),
            "size": path.stat().st_size,
        })
    manifest = {
        "schema": 1,
        "run_id": run_dir.name,
        "project": project.get("code", ""),
        "generated_at": utc_now(),
        "files": entries,
    }
    manifest_path = dest / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    sums = [f"{entry['sha256']}  {entry['path']}" for entry in entries]
    sums.append(f"{sha256_file(manifest_path)}  manifest.json")
    (dest / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    return {"dir": str(dest), "files": len(entries) + 1,
            "manifest_sha256": sha256_file(manifest_path),
            "total_bytes": sum(entry["size"] for entry in entries)}


def cmd_report(args) -> tuple[dict, int]:
    root = find_root(args.root)
    run_dir = Path(args.run).expanduser() if args.run else _latest_run(root)
    if run_dir is None or not run_dir.exists():
        raise CliError(EXIT_PRECOND, "找不到部署运行记录（fde/state/runs）")
    dest = Path(args.out).expanduser() if args.out else (
        root / "tmp" / "evidence" / f"fde-{run_dir.name}"
    )
    project = load_project(args.project)
    package = build_package(run_dir, root, dest, project)
    result = {"mode": "package", **package, "run_id": run_dir.name}

    token, api = resolve_token(args)
    if token and api and not args.offline:
        try:
            uploaded = []
            manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
            for entry in manifest["files"]:
                path = dest / entry["path"]
                content = base64.b64encode(path.read_bytes()).decode("ascii")
                status, body = api_call(api, "/fde/evidence", token, {
                    "kind": f"deploy-{path.suffix.lstrip('.') or 'file'}",
                    "filename": entry["path"],
                    "sha256": entry["sha256"],
                    "content_base64": content,
                    "summary": f"run {run_dir.name} 证据：{entry['path']}",
                    "run_id": args.backend_run_id or None,
                })
                uploaded.append({"file": entry["path"], "status": status, "ok": status in (200, 201)})
            result = {"mode": "online", **package, "run_id": run_dir.name, "uploaded": uploaded}
        except CliError as exc:
            result = {"mode": "offline-package", **package, "run_id": run_dir.name,
                      "reason": exc.message}
    return (result, EXIT_OK)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# eval / guardrails：把「答得准不准」「护栏是否到位」变成可验收的判据
# ---------------------------------------------------------------------------

# 门禁指标与默认阈值。阈值是「低于这个数就不该交付」的下限，不是优秀线。
EVAL_METRIC_LABELS = {
    "recall5": "Recall@5",
    "citation_precision": "引用正确率",
    "answer_accuracy": "答案正确率",
    "refusal_accuracy": "拒答准确率",
}
EVAL_GATE_DEFAULTS = {
    "recall5": 0.80,
    "answer_accuracy": 0.70,
    "refusal_accuracy": 0.80,
}
# 开拒答阈值会带来反向风险：正例题被判成「没依据」而不作答。
# 容忍少量误拒（上限 10%），超过就说明阈值标定过高，得先调阈值再交付。
EVAL_MAX_FALSE_REFUSAL_RATE = 0.10
# 注：引用正确率默认不做绝对门槛——它等于「命中数 / top_k」，参考文档只有一篇时
# 天花板就是 1/5=0.2，拿它卡阈值只会惩罚 top_k。需要时用 --min-citation-precision 显式开。
# 评测本身有抽样波动：允许比上一版低这么多，超过即判回归。
EVAL_BASELINE_TOLERANCE = 0.03

GUARDRAIL_LAYERS = ("prompt", "tools", "flow", "monitor")
GUARDRAIL_LABELS = {"prompt": "提示词层", "tools": "工具层", "flow": "流程层", "monitor": "监控层"}


def bearer_call(api: str, path: str, token: str = "", payload: dict | None = None,
                method: str = "POST", timeout: float = 60.0):
    """登录令牌调用：/auth/login 与 /knowledge/eval 走 Bearer，不走实施令牌。"""
    url = f"{api}{path}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=body, method=method)
    request.add_header("content-type", "application/json")
    if token:
        request.add_header("authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
            return response.status, (json.loads(text) if text.strip() else {})
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return exc.code, {"error": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CliError(EXIT_EXEC, f"连不上 {url}：{exc}") from exc


def resolve_api_root(args, env: dict[str, str]) -> str:
    """API 根优先级：--api > fde-project.json > 按 .env.deploy 的 WEB_PORT 推本地。"""
    explicit = getattr(args, "api", None)
    if explicit:
        return str(explicit).rstrip("/")
    project: dict = {}
    try:
        project = load_project(getattr(args, "project", None))
    except CliError:
        project = {}
    api = str(project.get("api") or "").rstrip("/")
    if api:
        return api
    return f"http://127.0.0.1:{env.get('WEB_PORT', '3000')}/api"


def api_login(api: str, email: str, password: str) -> str:
    status, body = bearer_call(api, "/auth/login", payload={"email": email, "password": password})
    if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
        raise CliError(EXIT_PRECOND, f"登录失败（HTTP {status}）：{redact(str(body))[:200]}")
    return str(body["access_token"])


def eval_gate(metrics: dict, thresholds: dict, baseline: dict | None = None,
              tolerance: float = EVAL_BASELINE_TOLERANCE) -> dict:
    """门禁判定：既看绝对门槛，也看相对上一版的回退。

    两个条件缺一不可——只卡绝对阈值会让「本来 0.95 掉到 0.81」的退化悄悄过关。
    """
    checks: list[dict] = []
    for metric, threshold in thresholds.items():
        label = EVAL_METRIC_LABELS.get(metric, metric)
        actual = metrics.get(metric)
        if actual is None:
            checks.append({
                "metric": metric, "label": label, "status": "SKIP",
                "threshold": round(float(threshold), 4), "actual": None, "baseline": None,
                "detail": "本次运行未产出该指标（纯检索口径不含答案质量）",
            })
            continue
        actual = float(actual)
        base = None if baseline is None else baseline.get(metric)
        below = actual + 1e-9 < float(threshold)
        regressed = base is not None and actual + 1e-9 < float(base) - tolerance
        reasons: list[str] = []
        if below:
            reasons.append(f"低于门槛 {float(threshold):.2f}")
        if regressed:
            reasons.append(f"较上一版 {float(base):.2f} 下降超过 {tolerance:.2f}")
        checks.append({
            "metric": metric, "label": label, "status": "FAIL" if reasons else "PASS",
            "threshold": round(float(threshold), 4), "actual": round(actual, 4),
            "baseline": None if base is None else round(float(base), 4),
            "detail": "；".join(reasons) or "达标",
        })
    failed = [check for check in checks if check["status"] == "FAIL"]
    return {"passed": not failed, "checks": checks, "failed": failed, "tolerance": tolerance}


def false_refusal_check(positives: int, false_refusals: int,
                        limit: float = EVAL_MAX_FALSE_REFUSAL_RATE) -> dict | None:
    """误拒率判定：拒答阈值调高的代价是「该答的答不了」，只盯 refusal_accuracy 会漏掉。"""
    if positives <= 0:
        return None
    rate = round(false_refusals / positives, 4)
    over = rate > limit + 1e-9
    return {
        "metric": "false_refusal_rate",
        "label": "误拒率",
        "status": "FAIL" if over else "PASS",
        "threshold": limit,
        "actual": rate,
        "baseline": None,
        "detail": (f"{false_refusals}/{positives} 道有答案的题被拒答，超过上限 {limit:.2f}，"
                   f"说明拒答阈值标定过高" if over else f"{false_refusals}/{positives} 道正例题被拒答"),
    }


def _pick_eval_set(api: str, token: str, wanted: str) -> dict:
    status, rows = bearer_call(api, "/knowledge/eval", token, method="GET")
    if status != 200 or not isinstance(rows, list):
        raise CliError(EXIT_EXEC, f"读取评测集失败（HTTP {status}）：{str(rows)[:200]}")
    if not rows:
        raise CliError(
            EXIT_PRECOND,
            "没有评测集：先导入客户金标准集（POST /knowledge/eval/import 或 /import-file）",
        )
    if not wanted:
        return rows[0]
    for row in rows:
        if wanted in {str(row.get("id")), str(row.get("name"))}:
            return row
    names = ", ".join(str(row.get("name")) for row in rows[:5])
    raise CliError(EXIT_PRECOND, f"找不到评测集：{wanted}（现有：{names}）")


def _fetch_baseline(api: str, token: str, set_id: str, current_run_id: str, wanted: str,
                    judge_mode: str | None) -> dict | None:
    status, rows = bearer_call(api, f"/knowledge/eval/runs?set_id={set_id}", token, method="GET")
    if status != 200 or not isinstance(rows, list):
        return None
    for row in rows:
        if str(row.get("id")) == str(current_run_id) or row.get("status") != "completed":
            continue
        if wanted != "last":
            # 指定了具体基线时按 id 取；口径差异留在结果里的 judge_mode 记录。
            return row if str(row.get("id")) == wanted else None
        if judge_mode and row.get("judge_mode") and row["judge_mode"] != judge_mode:
            continue
        return row
    return None


def evaluate_eval_gate(*, root: Path, env: dict[str, str], api: str, email: str, password: str,
                       set_name: str = "", baseline: str = "last", with_answer: bool = True,
                       top_k: int = 5, limit: int = 0, timeout: float = 900.0,
                       thresholds: dict | None = None) -> dict:
    """跑一次评测并按门槛判定，返回结构化结果（不落盘，调用方决定写哪里）。"""
    if not email or not password:
        raise CliError(
            EXIT_PRECOND,
            "缺少评测账号：用 --email/--password，或在 .env.deploy 配 PRIVATE_OWNER_EMAIL/PASSWORD",
        )
    token = api_login(api, email, password)
    eval_set = _pick_eval_set(api, token, set_name)
    stub = env.get("ALLOW_STUB") == "1" or not env.get("LLM_BASE_URL")
    # 桩模式下模型作答不是交付证据：自动退化到纯检索口径，并在结果里写明。
    use_answer = bool(with_answer) and not stub
    payload: dict = {"with_answer": use_answer, "top_k": int(top_k)}
    if limit:
        payload["limit"] = int(limit)
    status, result = bearer_call(
        api, f"/knowledge/eval/{eval_set['id']}/benchmark", token, payload, timeout=timeout
    )
    if status != 200 or not isinstance(result, dict) or not result.get("run_id"):
        raise CliError(EXIT_EXEC, f"评测运行失败（HTTP {status}）：{str(result)[:300]}")

    metrics = {metric: result.get(metric) for metric in EVAL_METRIC_LABELS}
    base_row = None
    if baseline and baseline != "none":
        base_row = _fetch_baseline(
            api, token, eval_set["id"], result.get("run_id"), baseline, result.get("judge_mode")
        )
    base_metrics = {k: (base_row or {}).get(k) for k in EVAL_METRIC_LABELS} if base_row else None

    # 按口径裁剪指标：后端在纯检索模式下把 answer_accuracy 记为 0.0（而不是空），
    # 直接比阈值会把它误判成「答得不对」。不产出的指标不该参与判定。
    effective = dict(thresholds or EVAL_GATE_DEFAULTS)
    skipped: dict[str, str] = {}
    if not use_answer:
        effective.pop("answer_accuracy", None)
        skipped["answer_accuracy"] = "本次为纯检索口径（桩模式），答案正确率不由本次运行判定"
    if int(result.get("negatives") or 0) == 0:
        effective.pop("refusal_accuracy", None)
        skipped["refusal_accuracy"] = "评测集没有负例题，拒答准确率不可测"
    gate = eval_gate(metrics, effective, base_metrics)
    positives = int(result.get("positives") or 0)
    false_refusals = int(result.get("false_refusals") or 0)
    refusal_check = false_refusal_check(positives, false_refusals)
    if refusal_check is not None:
        gate["checks"].append(refusal_check)
        gate["failed"] = [c for c in gate["checks"] if c["status"] == "FAIL"]
        gate["passed"] = not gate["failed"]
    gate["skipped"] = skipped
    refusal_hint = ""
    if int(result.get("negatives") or 0) > 0 and float(result.get("refusal_accuracy") or 0) < 0.8:
        refusal_hint = (
            "；拒答准确率偏低通常是两件事：策略里 refusal_enabled 关着，"
            "或 min_coverage（查询词覆盖率下限）标得比语料实际覆盖还高/还低。"
            "先看逐题明细里的 coverage 与 similarity，再定阈值"
        )
    return {
        "set": {"id": eval_set["id"], "name": eval_set.get("name"), "questions": result.get("questions")},
        "run_id": result.get("run_id"),
        "judge_mode": result.get("judge_mode"),
        "answer_graded": use_answer,
        "stub": stub,
        "metrics": {k: (None if v is None else round(float(v), 4)) for k, v in metrics.items()},
        "gate": gate,
        "baseline_run_id": (base_row or {}).get("id"),
        "baseline": None if base_metrics is None else {
            k: (None if v is None else round(float(v), 4)) for k, v in base_metrics.items()
        },
        "worst": (result.get("worst") or [])[:5],
        "captured_at": utc_now(),
        "note": (
            "桩模式（ALLOW_STUB=1 或未配置模型端点）：评测退化为纯检索口径，答案正确率不计入交付证据。"
            if stub else "答案正确率由金标准事实覆盖度打分，不是模型自评。"
        ) + refusal_hint,
    }


def cmd_eval(args) -> tuple[dict, int]:
    root = find_root(args.root)
    env_path = Path(args.env).expanduser() if args.env else root / ".env.deploy"
    env = parse_env_file(env_path)
    api = resolve_api_root(args, env)
    thresholds = dict(EVAL_GATE_DEFAULTS)
    for metric in EVAL_METRIC_LABELS:
        override = getattr(args, f"min_{metric}", None)
        if override is not None:
            thresholds[metric] = float(override)
    result = evaluate_eval_gate(
        root=root, env=env, api=api,
        email=args.email or env.get("PRIVATE_OWNER_EMAIL", ""),
        password=args.password or env.get("PRIVATE_OWNER_PASSWORD", ""),
        set_name=args.set or "", baseline=args.baseline,
        with_answer=not args.retrieval_only, top_k=args.top_k, limit=args.limit,
        timeout=args.timeout, thresholds=thresholds,
    )
    out_dir = root / "tmp" / "evidence" / f"eval-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence = out_dir / "eval.json"
    evidence.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["evidence"] = str(evidence)
    return (result, EXIT_OK if result["gate"]["passed"] else EXIT_VERIFY)


def _guard(checks: list[dict], layer: str, cid: str, title: str, status: str, detail: str) -> None:
    checks.append({"layer": layer, "id": cid, "title": title, "status": status, "detail": detail})


def cmd_guardrails(args) -> tuple[dict, int]:
    """四层护栏逐项核验。平台管的是机制，这里管的是「机制在这套部署里真的开着」。"""
    root = find_root(args.root)
    env_path = Path(args.env).expanduser() if args.env else root / ".env.deploy"
    env = parse_env_file(env_path)
    api = resolve_api_root(args, env)
    email = args.email or env.get("PRIVATE_OWNER_EMAIL", "")
    password = args.password or env.get("PRIVATE_OWNER_PASSWORD", "")
    if not email or not password:
        raise CliError(EXIT_PRECOND, "缺少账号：用 --email/--password，或配 PRIVATE_OWNER_EMAIL/PASSWORD")
    token = api_login(api, email, password)
    private = env.get("SALES_MODE", "private") == "private"
    checks: list[dict] = []

    # 1) 提示词层：模型通道是否真实、提示词模板是否可读
    stub = env.get("ALLOW_STUB") == "1" or not env.get("LLM_BASE_URL")
    _guard(checks, "prompt", "model_channel", "模型通道",
           "WARN" if stub else "PASS",
           "桩模式：对话不经过真实模型，不能作为交付证据" if stub
           else f"{env.get('LLM_MODEL', '')} @ {env.get('LLM_BASE_URL', '')}")
    status, rows = bearer_call(api, "/admin/prompt-templates", token, method="GET")
    if status == 200 and isinstance(rows, (list, dict)):
        count = len(rows)
        _guard(checks, "prompt", "prompt_templates", "提示词模板可读",
               "PASS" if count else "WARN", f"{count} 个模板")
    elif status == 403 and private:
        _guard(checks, "prompt", "prompt_templates", "提示词模板可读", "SKIP",
               "私有化形态不交付运营台，平台级模板接口按设计不可用")
    else:
        _guard(checks, "prompt", "prompt_templates", "提示词模板可读", "WARN", f"HTTP {status}")

    # 2) 工具层：审批通道与安全规则
    status, body = bearer_call(api, "/approvals?limit=1", token, method="GET")
    rows = body.get("items") if isinstance(body, dict) else body
    _guard(checks, "tools", "approvals", "人工审批通道可读",
           "PASS" if status == 200 else "FAIL", f"HTTP {status}，{len(rows or [])} 条")
    status, rules = bearer_call(api, "/admin/safety-rules", token, method="GET")
    if status == 200 and isinstance(rules, list):
        _guard(checks, "tools", "safety_rules", "安全规则已配置",
               "PASS" if rules else "WARN", f"{len(rules)} 条规则")
    elif status == 403 and private:
        _guard(checks, "tools", "safety_rules", "安全规则已配置", "SKIP",
               "私有化形态不交付运营台，平台级安全规则接口按设计不可用")
    else:
        _guard(checks, "tools", "safety_rules", "安全规则已配置", "WARN", f"HTTP {status}")

    # 检索侧护栏：没有拒答阈值，无关问题会被强行作答（客户看到的就是编造答案）。
    status, strategies = bearer_call(api, "/knowledge/search/strategies", token, method="GET")
    if status == 200 and isinstance(strategies, list):
        active = [row for row in strategies if str(row.get("status")) == "active"] or strategies
        enabled = [row for row in active if row.get("refusal_enabled")]
        if not active:
            _guard(checks, "tools", "retrieval_refusal", "拒答阈值已启用", "PASS",
                   "未显式建策略，走平台默认（refusal_enabled=true, min_score=0.35, "
                   "min_coverage=0.25）；建议建策略以便留痕与灰度")
        elif enabled:
            scores = ", ".join(f"{float(row.get('min_score') or 0):.2f}" for row in enabled)
            covers = ", ".join(f"{float(row.get('min_coverage') or 0):.2f}" for row in enabled)
            _guard(checks, "tools", "retrieval_refusal", "拒答阈值已启用", "PASS",
                   f"{len(enabled)}/{len(active)} 条策略启用，min_score={scores}，min_coverage={covers}")
        else:
            _guard(checks, "tools", "retrieval_refusal", "拒答阈值已启用", "FAIL",
                   f"{len(active)} 条策略全部关闭拒答：无关问题会被强行作答")
    else:
        _guard(checks, "tools", "retrieval_refusal", "拒答阈值已启用", "WARN", f"HTTP {status}")

    # 3) 流程层：单回合超时、输出上限、并发上限、Agent 步数上限
    try:
        turn_timeout = int(env.get("TURN_TIMEOUT_MS") or 0)
    except ValueError:
        turn_timeout = 0
    _guard(checks, "flow", "turn_timeout", "单回合超时已设置",
           "PASS" if 0 < turn_timeout <= 300000 else "FAIL", f"TURN_TIMEOUT_MS={turn_timeout or '未设置'}")
    try:
        max_bytes = int(env.get("TURN_MAX_OUTPUT_BYTES") or 0)
    except ValueError:
        max_bytes = 0
    _guard(checks, "flow", "output_limit", "输出字节上限已设置",
           "PASS" if 0 < max_bytes <= 8 * 1024 * 1024 else "FAIL",
           f"TURN_MAX_OUTPUT_BYTES={max_bytes or '未设置'}")
    steps_file = root / "backend" / "app" / "services" / "multi_agent.py"
    match = re.search(r"^MAX_STEPS\s*=\s*(\d+)", steps_file.read_text(encoding="utf-8"), re.M) \
        if steps_file.exists() else None
    _guard(checks, "flow", "max_steps", "Agent 单次步数上限",
           "PASS" if match and 0 < int(match.group(1)) <= 100 else "WARN",
           f"MAX_STEPS={match.group(1) if match else '未找到'}")

    # 4) 监控层：审计可读、数据库方言
    status, body = bearer_call(api, "/audit?limit=1", token, method="GET")
    rows = body.get("items") if isinstance(body, dict) else body
    _guard(checks, "monitor", "audit", "审计留痕可读",
           "PASS" if status == 200 and rows else "FAIL",
           f"HTTP {status}，{len(rows or [])} 条")
    status, health = bearer_call(api, "/health", token, method="GET")
    dialect = (health or {}).get("database", {}).get("dialect") if isinstance(health, dict) else None
    _guard(checks, "monitor", "dialect", "生产数据库方言",
           "PASS" if dialect == "postgresql" else "WARN", f"dialect={dialect}")

    summary = {
        level: sum(1 for check in checks if check["status"] == level)
        for level in ("PASS", "WARN", "FAIL", "SKIP")
    }
    layers = [
        {"layer": layer, "label": GUARDRAIL_LABELS[layer],
         "checks": [check for check in checks if check["layer"] == layer]}
        for layer in GUARDRAIL_LAYERS
    ]
    payload = {"layers": layers, "summary": summary, "captured_at": utc_now(),
               "sales_mode": env.get("SALES_MODE", "private")}
    state_dir = root / "fde" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    evidence = state_dir / "guardrails.json"
    evidence.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    payload["evidence"] = str(evidence)
    return (payload, EXIT_OK if summary["FAIL"] == 0 else EXIT_VERIFY)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401 - 覆盖以输出 JSON
        raise CliError(EXIT_ARG, message)


def build_parser() -> Parser:
    parser = Parser(prog="fde.py", description="Ruopu FDE 实施 CLI（仅标准库）")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: Parser) -> Parser:
        p.add_argument("--root", help="Ruopu 仓库根（默认向上查找 scripts/deploy_up.sh）")
        p.add_argument("--project", help="fde-project.json 或实施项目目录")
        p.add_argument("--api", help="工作台 API 根（如 https://ops.example.com/api）")
        p.add_argument("--token", help="实施令牌（也可用 FDE_TOKEN）")
        return p

    init = sub.add_parser("init", help="生成实施项目骨架与 env 模板")
    init.add_argument("--dir", required=True, help="实施项目目录")
    init.add_argument("--code", required=True, help="项目编号（用于台账）")
    init.add_argument("--name", default="", help="客户名称")
    init.add_argument("--mode", default="private", choices=["private", "saas"])
    init.add_argument("--token", default="", help="实施令牌（写入 .fde-token，0600）")
    init.add_argument("--api", default="", help="工作台 API 根（写入 fde-project.json）")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init)

    plan = common(sub.add_parser("plan", help="打印六阶段部署计划"))
    plan.add_argument("passthrough", nargs="*", help=argparse.SUPPRESS)
    plan.set_defaults(func=cmd_plan)

    preflight = common(sub.add_parser("preflight", help="主机、资源、端口、时钟与模型端点体检"))
    preflight.add_argument("--env", help=".env.deploy 路径")
    preflight.set_defaults(func=cmd_preflight)

    render = common(sub.add_parser("render", help="渲染 .env 与入口配置（密钥不回显）"))
    render.add_argument("--template", required=True)
    render.add_argument("--out", required=True)
    render.add_argument("--env", help="取值来源（通常是 .env.deploy）")
    render.add_argument("--set", action="append", metavar="K=V")
    render.set_defaults(func=cmd_render)

    deploy = common(sub.add_parser("deploy", help="调用部署引擎"))
    deploy.add_argument("--mode", default="private", choices=["private", "saas"])
    deploy.add_argument("--skip-build", action="store_true")
    deploy.add_argument("--offline", action="store_true")
    deploy.add_argument("--allow-stub", action="store_true")
    deploy.add_argument("--from", dest="from_stage", help="从指定阶段开始")
    deploy.add_argument("--resume", action="store_true")
    deploy.add_argument("--rollback", help="回滚到快照（snap-… 或 latest）")
    deploy.add_argument("--data-host", help="双机数据节点 host[:port]")
    deploy.add_argument("--proxy", help="显式代理地址")
    deploy.set_defaults(func=cmd_deploy)

    upgrade = common(sub.add_parser("upgrade", help="升级：备份 → 快照 → 迁移 → 重启 → 验证"))
    upgrade.add_argument("--version", required=True)
    upgrade.add_argument("--skip-build", action="store_true")
    upgrade.add_argument("--allow-stub", action="store_true")
    upgrade.add_argument("--offline", action="store_true")
    upgrade.add_argument("--data-host")
    upgrade.add_argument("--proxy")
    upgrade.set_defaults(func=cmd_upgrade, mode="private")

    accept = common(sub.add_parser("accept", help="运行端到端验收（复用 deploy_smoke.py）"))
    accept.add_argument("--env", help=".env.deploy 路径")
    accept.add_argument("--email", help="评测用登录账号（默认取 PRIVATE_OWNER_EMAIL）")
    accept.add_argument("--password", help="评测用登录口令（默认取 PRIVATE_OWNER_PASSWORD）")
    accept.add_argument("--eval", action="store_true", help="同时跑评测集门禁（答得准不准）")
    accept.add_argument("--eval-set", help="评测集名称或 ID（默认取最新）")
    accept.set_defaults(func=cmd_accept)

    ev = common(sub.add_parser("eval", help="跑金标准评测集并按门槛判定"))
    ev.add_argument("--env", help=".env.deploy 路径")
    ev.add_argument("--email", help="登录账号（默认取 PRIVATE_OWNER_EMAIL）")
    ev.add_argument("--password", help="登录口令（默认取 PRIVATE_OWNER_PASSWORD）")
    ev.add_argument("--set", help="评测集名称或 ID（默认取最新）")
    ev.add_argument("--baseline", default="last", help="基线：last / none / 具体 run_id")
    ev.add_argument("--retrieval-only", action="store_true", help="只算检索与拒答，不做模型作答")
    ev.add_argument("--top-k", type=int, default=5)
    ev.add_argument("--limit", type=int, default=0, help="只跑前 N 题（调试用）")
    ev.add_argument("--timeout", type=float, default=900.0, help="单次评测超时秒数")
    for metric in EVAL_METRIC_LABELS:
        ev.add_argument(f"--min-{metric.replace('_', '-')}", dest=f"min_{metric}",
                        type=float, default=None, help=f"{EVAL_METRIC_LABELS[metric]} 门槛")
    ev.set_defaults(func=cmd_eval)

    gr = common(sub.add_parser("guardrails", help="四层护栏逐项核验（提示词/工具/流程/监控）"))
    gr.add_argument("--env", help=".env.deploy 路径")
    gr.add_argument("--email", help="登录账号（默认取 PRIVATE_OWNER_EMAIL）")
    gr.add_argument("--password", help="登录口令（默认取 PRIVATE_OWNER_PASSWORD）")
    gr.set_defaults(func=cmd_guardrails)

    report = common(sub.add_parser("report", help="上报工作台或生成证据包"))
    report.add_argument("--run", help="运行目录（默认最近一次）")
    report.add_argument("--out", help="证据包输出目录")
    report.add_argument("--offline", action="store_true", help="只生成证据包，不联网")
    report.add_argument("--backend-run-id", help="已存在的工作台运行 ID")
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    started = time.time()
    command = ""
    try:
        args = build_parser().parse_args(argv)
        command = args.command
        data, code = args.func(args)
        payload = {"ok": code == EXIT_OK, "command": command, "code": code, "data": data,
                   "duration_ms": int((time.time() - started) * 1000)}
    except CliError as exc:
        code = exc.exit_code
        payload = {"ok": False, "command": command, "code": code,
                   "error": {"message": exc.message, **exc.detail},
                   "duration_ms": int((time.time() - started) * 1000)}
    print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
