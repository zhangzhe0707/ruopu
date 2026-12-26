"""跑金标准集：入库语料 → 导入题库 → 真实模型作答 → 输出指标。

这是一个可复跑的验收脚本，不是一次性脚本：换成客户语料和客户题库，
只要目录结构不变就能直接跑，指标口径完全一致。

用法（在 ruopu 目录）：
    .venv/Scripts/python.exe ../eval-sets/run_gold_eval.py --limit 3     # 先试 3 题
    .venv/Scripts/python.exe ../eval-sets/run_gold_eval.py               # 全量 120 题

前置：后端在 --base 上运行，且 .env 里配了真实模型通道。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent

CHECKS: list[tuple[bool, str, str]] = []


def call(
    base: str,
    method: str,
    path: str,
    body=None,
    token: str | None = None,
    raw: bytes | None = None,
    timeout: int = 180,
):
    data = raw
    headers = {"content-type": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    if raw is not None:
        headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8", "replace")
            return response.status, (json.loads(payload) if payload.strip().startswith(("{", "[")) else payload)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def check(ok: bool, name: str, detail: str = "") -> None:
    CHECKS.append((ok, name, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def title_of(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.stem


def _summary_from_run(detail: dict) -> dict:
    """把落库的运行明细还原成与接口相同的摘要，供断线后取回。"""

    details = detail.get("details") or []
    pos = [item for item in details if item.get("kind") == "positive"]
    neg = [item for item in details if item.get("kind") == "negative"]
    strict = sum(1 for item in pos if item.get("coverage", 0) >= 1.0 and item.get("recall_hit"))
    false_refusals = sum(1 for item in pos if item.get("false_refusal"))
    worst = sorted(
        [item for item in pos if item.get("coverage", 1) < 1.0],
        key=lambda item: item.get("coverage", 0),
    )[:8]
    return {
        "run_id": detail["id"],
        "set_id": detail["set_id"],
        "set_name": "（从落库结果取回）",
        "questions": len(details),
        "positives": len(pos),
        "negatives": len(neg),
        "recall5": detail["recall5"],
        "top1_rate": round(
            sum(1 for item in pos if item.get("top1")) / max(1, len(pos)), 4
        ),
        "citation_precision": detail["citation_precision"],
        "answer_accuracy": detail["answer_accuracy"],
        "strict_accuracy": round(strict / max(1, len(pos)), 4),
        "false_refusals": false_refusals,
        "refusal_accuracy": detail["refusal_accuracy"],
        "avg_latency_ms": detail["avg_latency_ms"],
        "judge_mode": detail["judge_mode"],
        "channels": sorted({item.get("channel") for item in details if item.get("channel")}),
        "source": "imported",
        "worst": worst,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080/api")
    parser.add_argument("--file", default=str(HERE / "enterprise-policy-gold-120.jsonl"))
    parser.add_argument("--corpus", default=str(HERE / "corpus"))
    parser.add_argument("--name", default="企业制度金标准 120 问")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", default=str(HERE.parent / "ruopu" / "tmp" / "evidence" / "gold-eval-result.json"))
    args = parser.parse_args()

    stamp = time.strftime("%H%M%S")
    status, owner = call(
        args.base,
        "POST",
        "/auth/register",
        {
            "email": f"gold{stamp}@eval.test",
            "password": "GoldEval!2026",
            "display_name": "金标准评测",
            "tenant_name": f"金标准评测 {stamp}",
        },
    )
    if status != 200 or not isinstance(owner, dict):
        check(False, "开通评测租户", f"http={status} {str(owner)[:160]}")
        return 1
    token = owner["access_token"]
    check(True, "开通评测租户", f"tenant={owner['tenant']['id'][:14]}…")

    corpus_files = sorted(Path(args.corpus).glob("*.md"))
    if not corpus_files:
        check(False, "找到语料文件", args.corpus)
        return 1
    ingested = 0
    for path in corpus_files:
        status, body = call(
            args.base,
            "POST",
            "/knowledge/text",
            {"title": title_of(path), "content": path.read_text(encoding="utf-8"), "source_type": "md"},
            token=token,
        )
        if status == 200 and isinstance(body, dict):
            ingested += 1
        else:
            check(False, f"入库 {path.name}", f"http={status} {str(body)[:120]}")
    check(ingested == len(corpus_files), "语料全部入库", f"{ingested}/{len(corpus_files)} 篇")

    raw = Path(args.file).read_bytes()
    boundary = "----gold" + stamp
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{args.name}\r\n".encode("utf-8"),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"corpus_note\"\r\n\r\n"
            f"自建仿真实企业制度 {len(corpus_files)} 篇；人工标注标准答案与必中事实；"
            f"非客户真实语料，指标仅代表该语料下的平台能力\r\n"
        ).encode("utf-8"),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"gold.jsonl\"\r\n"
            "Content-Type: application/jsonl\r\n\r\n"
        ).encode("utf-8"),
        raw,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    request = urllib.request.Request(
        f"{args.base}/knowledge/eval/import-file",
        data=b"".join(parts),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            status, imported = response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        status, imported = exc.code, exc.read().decode("utf-8", "replace")
    check(
        status == 200 and isinstance(imported, dict),
        "导入金标准题库",
        f"http={status} {json.dumps(imported, ensure_ascii=False)[:200] if isinstance(imported, dict) else str(imported)[:200]}",
    )
    if status != 200 or not isinstance(imported, dict):
        return 1
    set_id = imported["id"]

    code, runs_before = call(args.base, "GET", "/knowledge/eval/runs", token=token)
    before = {row["id"] for row in runs_before} if code == 200 and isinstance(runs_before, list) else set()
    started = time.time()
    try:
        status, result = call(
            args.base,
            "POST",
            f"/knowledge/eval/{set_id}/benchmark",
            {"with_answer": True, "limit": args.limit},
            token=token,
            timeout=1500,
        )
    except (TimeoutError, OSError) as exc:
        # 整集跑分是分钟级操作：连接先断不代表没跑完。结果会落库，轮询取回。
        print(f"[INFO] 连接中断（{exc.__class__.__name__}），改为等待服务端落库后取回结果…", flush=True)
        status, result = 0, None
        deadline = time.time() + 1200
        while time.time() < deadline:
            time.sleep(15)
            code, runs = call(args.base, "GET", "/knowledge/eval/runs", token=token)
            if code != 200 or not isinstance(runs, list):
                continue
            fresh = [row for row in runs if row["id"] not in before and row.get("set_id") == set_id]
            if fresh:
                code, detail = call(args.base, "GET", f"/knowledge/eval/runs/{fresh[0]['id']}", token=token)
                if code == 200 and isinstance(detail, dict):
                    status, result = 200, _summary_from_run(detail)
                    break
    elapsed = round(time.time() - started, 1)
    if status != 200 or not isinstance(result, dict):
        check(False, "跑分", f"http={status} {str(result)[:200]}")
        return 1

    print()
    print(f"耗时 {elapsed}s  题目 {result['questions']}（有答案 {result['positives']} / 应拒答 {result['negatives']}）")
    print(f"通道 {', '.join(result['channels']) or '(none)'}   评分口径 {result['judge_mode']}")
    print(f"Recall@5          {result['recall5']:.2%}")
    if "top1_rate" in result:
        print(f"参考文档排第一    {result['top1_rate']:.2%}")
    print(f"引用精确率        {result['citation_precision']:.2%}")
    print(f"答案正确率        {result['answer_accuracy']:.2%}   (事实覆盖)")
    print(f"严格通过率        {result['strict_accuracy']:.2%}   (事实全中 且 召回命中)")
    print(f"拒答准确率        {result['refusal_accuracy']:.2%}")
    print(f"有答案却拒答      {result.get('false_refusals', 0)} 题")
    print(f"平均时延          {result['avg_latency_ms']} ms")
    if result.get("worst"):
        print("\n覆盖最低的几题：")
        for entry in result["worst"]:
            print(f"  {entry.get('coverage', 0):.2f}  {entry['question'][:40]}  缺 {entry.get('missing')}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "base": args.base,
                "set_id": set_id,
                "elapsed_s": elapsed,
                "result": result,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n结果写入 {out}")
    passed = sum(1 for ok, _, _ in CHECKS if ok)
    print(f"总计 {passed}/{len(CHECKS)} 通过")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
