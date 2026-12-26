"""重排：确定性规则分 + 可选的模型打分。

为什么要两种：
- `rules` 不花钱、结果可复现，离线用例与无模型环境靠它；
- `model` 用真实模型对「查询 vs 候选片段」做相关性打分，能纠正「词面重合高但不相关」
  这类错误排序——这是纯规则永远做不到的。

诚实的边界：
- 模型打分只给相关度，不改写片段内容，也不决定答/拒答（那由阈值与决策层负责）；
- 解析失败、模型不可用、返回的 id 不在候选集内，一律回落规则并把原因写进 meta，
  不会把「没打分」当成「打了 0 分」。
"""

from __future__ import annotations

import json
import re
import time

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ValidationError
from app.services import model_gateway

MODES = ("rules", "model", "auto")
# 候选太多会推高成本与延迟，同时降低模型判断精度；12 条足够覆盖 top-5 的重排。
MAX_CANDIDATES = 12
SNIPPET_CHARS = 400

SYSTEM_PROMPT = (
    "你是检索结果重排器。给定一个查询和若干候选片段，逐条判断片段能在多大程度上"
    "回答该查询，给出 0 到 1 的相关度。只依据片段内容，不要补充外部知识。"
    '只输出 JSON，格式：{"scores":[{"id":"片段编号","score":0.0}]}'
)


def resolve_mode(requested: str = "") -> str:
    """确定本次重排用哪种模式；auto 在无模型时回落到 rules。"""

    settings = get_settings()
    mode = str(requested or settings.rerank_mode or "rules").strip().lower()
    if mode not in MODES:
        raise ValidationError("重排模式只能是 rules / model / auto")
    if mode == "auto":
        return "model" if settings.llm_configured else "rules"
    return mode


def _prompt(query: str, hits: list[dict]) -> str:
    lines = [f"查询：{query}", "", "候选片段："]
    for index, hit in enumerate(hits[:MAX_CANDIDATES], start=1):
        snippet = re.sub(r"\s+", " ", str(hit.get("snippet") or ""))[:SNIPPET_CHARS]
        lines.append(f"[{index}] 标题：{hit.get('title', '')}")
        lines.append(f"    内容：{snippet}")
    lines.append("")
    lines.append("按编号给出相关度。")
    return "\n".join(lines)


def parse_scores(text: str, ids_by_number: dict[str, str]) -> dict[str, float]:
    """从模型回复里取分数。

    模型偶尔会包代码围栏或加一句说明，所以先定位第一个 JSON 对象再解析；
    编号既可以是 "[1]" 这样的序号，也允许模型直接回 chunk_id。
    """

    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("回复中没有 JSON")
    payload = json.loads(raw[start : end + 1])
    items = payload.get("scores") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise ValueError("scores 不是数组")

    scores: dict[str, float] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or item.get("chunk_id") or "").strip()
        number = re.sub(r"[^0-9]", "", key)
        chunk_id = ids_by_number.get(number) or (key if key in ids_by_number.values() else "")
        if not chunk_id:
            continue
        try:
            value = float(item.get("score"))
        except (TypeError, ValueError):
            continue
        scores[chunk_id] = round(max(0.0, min(1.0, value)), 4)
    if not scores:
        raise ValueError("没有任何可用的打分")
    return scores


def score_hits(session: Session, query: str, hits: list[dict]) -> tuple[dict[str, float], dict]:
    """调真实模型给候选打相关度。失败直接抛，由调用方决定回落。"""

    settings = get_settings()
    if not settings.llm_configured:
        raise RuntimeError("未配置模型，无法做模型重排")
    candidates = hits[:MAX_CANDIDATES]
    ids_by_number = {
        str(index): hit["chunk_id"] for index, hit in enumerate(candidates, start=1)
    }
    started = time.monotonic()
    result = model_gateway.complete(
        session,
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _prompt(query, candidates)},
        ],
        agent_key="rerank",
        temperature=0.0,
        max_tokens=600,
    )
    scores = parse_scores(result["reply"], ids_by_number)
    # complete() 的 channel 可能是对象也可能是 dict（不同调用路径），两种都取到名字
    channel = result.get("channel")
    if isinstance(channel, dict):
        model_name = str(channel.get("model") or "")
        channel_kind = str(channel.get("kind") or "")
    else:
        model_name = str(getattr(channel, "model", "") or "")
        channel_kind = str(getattr(channel, "kind", "") or "")
    meta = {
        "mode": "model",
        "model": model_name,
        "channel": channel_kind,
        "usage": result.get("usage") or {},
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "candidates": len(candidates),
        "scored": len(scores),
    }
    return scores, meta
