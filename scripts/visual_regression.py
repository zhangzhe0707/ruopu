"""视觉回归：8 个关键页面截图 + 像素差异比对（不进默认 CI）。

为什么是「可选关卡」：截图依赖真实浏览器与登录态，跑一次约 40 秒，而且
接口数据变化也会让画面变化。放进默认流水线只会被注释掉；单独一条命令、
发版前与 UI 大改后手动跑，才有人真的用。

用法：
    ./.venv/Scripts/python.exe scripts/visual_regression.py --update   # 重建基线
    ./.venv/Scripts/python.exe scripts/visual_regression.py            # 比对

前置：后端与前端在跑（默认 http://127.0.0.1:5173 与 /api），本机有 Edge。
差异口径：裁掉顶部 120px（顶栏有日期与灯位，天然天天变），其余区域按
「不一致像素占比」计算，超过阈值即失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "web/public/__visual_seed.html"
EDGE = Path(os.environ.get("EDGE_BIN", r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"))

PAGES = [
    ("home", "/"),
    ("tasks", "/tasks"),
    ("chat", "/chat"),
    ("knowledge", "/knowledge"),
    ("skills", "/skills"),
    ("usage", "/usage/cost"),
    ("audit", "/audit"),
    ("models", "/models"),
]

SEED_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>seed</title></head>
<body><script>
const p = new URLSearchParams(location.search)
localStorage.setItem('ruopu.token', p.get('token') || '')
localStorage.setItem('ruopu.theme', p.get('theme') || 'light')
localStorage.setItem('ruopu.onboarding.collapsed', '1')
// 路由是 hash 模式（createWebHashHistory），裸路径会被服务端吞成首页
const next = p.get('next') || '/'
location.replace('/#' + next)
</script></body></html>
"""


def http_json(url: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode())


def register_token(base: str) -> str:
    """每次跑都开一个一次性租户：截图数据干净，也不污染演示库。"""
    stamp = int(time.time())
    body = {
        "email": f"visual{stamp}@ruopu.test",
        "password": "Visual-Regress-2026",
        "tenant_name": f"视觉回归 {stamp}",
    }
    result = http_json(f"{base}/api/auth/register", body)
    # 后端返回的是 `access_token`（OAuth2 风格），沿用旧字段名会静默拿到空串
    return result.get("access_token") or result.get("token") or ""


def shot(base: str, token: str, route: str, target: Path) -> None:
    """用 Playwright 截图：等网络空闲再拍，动画强制到终态。

    旧实现走 Edge 命令行的 --virtual-time-budget，虚拟时间会在接口没回来时
    就触发截图，首页与对话页偶尔被截成登录页。基线一旦混进错图，之后每次
    比对都是在拿两张错图互相印证——所以这里换成能等状态的截图器。
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "node",
        str(ROOT / "web" / "scripts" / "visual-shot.mjs"),
        "--base",
        base,
        "--token",
        token,
        "--next",
        route,
        "--out",
        str(target),
    ]
    subprocess.run(cmd, check=True, cwd=ROOT / "web", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)


def compare(baseline: Path, current: Path, crop_top: int = 120, threshold: float = 0.002) -> float:
    from PIL import Image, ImageChops

    with Image.open(baseline) as a, Image.open(current) as b:
        if a.size != b.size:
            return 1.0
        box = (0, crop_top, a.width, a.height)
        left = a.convert("RGB").crop(box)
        right = b.convert("RGB").crop(box)
        diff = ImageChops.difference(left, right)
        hist = diff.convert("L").histogram()
        changed = sum(hist[16:])  # 忽略 ±15 的抖动（抗锯齿、字体栅格）
        total = left.width * left.height
        return changed / total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:5173")
    parser.add_argument("--api", default="http://127.0.0.1:8080")
    parser.add_argument("--baseline", default=str(ROOT / "tmp/visual/baseline"))
    parser.add_argument("--out", default=str(ROOT / "tmp/visual/current"))
    parser.add_argument("--update", action="store_true", help="把本次截图写成新基线")
    parser.add_argument("--only", default="", help="逗号分隔的页面名")
    args = parser.parse_args()

    if not EDGE.exists():
        print(f"[SKIP] 没找到 Edge：{EDGE}（可用 EDGE_BIN 指定）")
        return 0

    base_dir = Path(args.baseline)
    out_dir = Path(args.out)
    pages = [item for item in PAGES if not args.only or item[0] in args.only.split(",")]

    SEED.parent.mkdir(parents=True, exist_ok=True)
    SEED.write_text(SEED_HTML, encoding="utf-8")
    try:
        token = register_token(args.api)
        failed = 0
        for name, route in pages:
            current = out_dir / f"{name}.png"
            shot(args.base, token, route, current)
            if args.update:
                base_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(current, base_dir / f"{name}.png")
                print(f"[BASE] {name} {current.stat().st_size} bytes")
                continue
            baseline = base_dir / f"{name}.png"
            if not baseline.exists():
                print(f"[SKIP] {name} 没有基线，先跑一次 --update")
                continue
            ratio = compare(baseline, current)
            verdict = "OK  " if ratio <= 0.002 else "DIFF"
            if ratio > 0.002:
                failed += 1
            print(f"[{verdict}] {name:10s} 差异 {ratio * 100:.3f}%")
        if not args.update and failed:
            print(f"视觉回归失败：{failed} 个页面超过阈值 0.2%")
            return 1
        if not args.update:
            print("视觉回归通过：全部页面差异在阈值内")
        return 0
    finally:
        # 种子页只在这一分钟内存在，避免把「能注入 token 的页面」留在产物里
        SEED.unlink(missing_ok=True)
        shutil.rmtree(ROOT / "tmp" / "visual" / "_profile", ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
