"""嵌入与检索通道解析。

有嵌入模型配置时走真实 /embeddings；否则明确回落到关键词检索，
并把通道标记为 keyword，界面上必须展示这一点，避免把关键词结果当成语义检索。
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor

import httpx

from app.core.config import get_settings

logger = logging.getLogger("ruopu.embeddings")

TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# 上游对「单请求条数」有硬上限：text-embedding-v4 超过 10 条直接
# 400 InvalidParameter: batch size is invalid。8MB 文档能切出 5000+ 块，
# 一次性提交既超条数也超体积，所以必须分批，默认 10。
EMBED_BATCH_SIZE_DEFAULT = 10
# 单批只有 10 条，8MB 文档 5000+ 块就是 500+ 个请求；串行跑要 5 分钟以上，
# 会先撞上网关的 300 秒读超时。并发 4 路是保守值：再高更容易触发上游限流。
EMBED_CONCURRENCY_DEFAULT = 4
# 429/5xx/超时属于可重试；400 这类参数错误重试没有意义。
RETRY_STATUS = {429, 500, 502, 503, 504}


def _batch_size() -> int:
    return max(1, min(64, int(get_settings().embedding_batch_size or EMBED_BATCH_SIZE_DEFAULT)))


def _concurrency() -> int:
    return max(1, min(8, int(get_settings().embedding_concurrency or EMBED_CONCURRENCY_DEFAULT)))


@dataclass
class EmbeddingResult:
    # 元素为 None 表示这一条没有拿到向量（仅在 tolerate_partial 下出现）：
    # 5000 块的文档不该因为某一批瞬时 500 就整篇丢掉已经算好的部分。
    vectors: list[list[float] | None] | None
    channel: str
    reason: str = ""
    failed: int = 0


def embedding_ready() -> bool:
    settings = get_settings()
    return bool(settings.embedding_base_url and settings.embedding_api_key and settings.llm_embedding_model)


def embed(texts: list[str], tolerate_partial: bool = False) -> EmbeddingResult:
    """把文本切成批并发取向量。

    tolerate_partial=False（默认）：任一批失败即整次失败，调用方回落到关键词。
    同步入库这类小文档用它——要么全语义要么全关键词，口径简单。
    tolerate_partial=True：失败的批次记为 None 继续跑，把「哪些没算上」交给
    调用方决定。后台索引 8MB 文档要用它：一次瞬时 500 不该让 5000 块白算。
    """

    if not texts:
        return EmbeddingResult(vectors=[], channel="keyword")
    if not embedding_ready():
        return EmbeddingResult(
            vectors=None,
            channel="keyword",
            reason="未配置 LLM_EMBEDDING_MODEL，检索使用关键词匹配",
        )
    settings = get_settings()
    size = _batch_size()
    try:
        batches = [(index, texts[start : start + size]) for index, start in enumerate(range(0, len(texts), size))]
        with httpx.Client(timeout=settings.embedding_timeout_seconds) as client:
            with ThreadPoolExecutor(max_workers=_concurrency()) as pool:
                # httpx.Client 是线程安全的；顺序由批次下标还原，与完成先后无关。
                parts = list(
                    pool.map(
                        lambda item: _batch_outcome(client, settings, item[1], item[0], tolerate_partial),
                        batches,
                    )
                )
        vectors: list[list[float] | None] = []
        failures: list[str] = []
        for (_batch_index, batch), part in zip(batches, parts):
            if isinstance(part, str):
                failures.append(part)
                # 按这一批的真实长度补 None：最后一批通常不满，用固定 batch_size
                # 会产生偏移，只能靠末尾截断遮掩。
                vectors.extend([None] * len(batch))
            else:
                vectors.extend(part)
        if len(vectors) != len(texts):
            raise RuntimeError("嵌入总数与输入不一致")
        if not failures:
            return EmbeddingResult(vectors=vectors, channel="semantic")
        if not tolerate_partial:
            raise RuntimeError(failures[0])
        failed = sum(1 for vector in vectors if vector is None)
        if failed >= len(texts):
            return EmbeddingResult(vectors=None, channel="keyword", reason=failures[0])
        return EmbeddingResult(
            vectors=vectors,
            channel="semantic",
            reason="；".join(sorted(set(failures)))[:300],
            failed=failed,
        )
    except Exception as exc:  # noqa: BLE001 - 任何失败都回落到关键词并说明原因
        # 原因必须带出来：只写类名的话，运维看到「RuntimeError」根本无从下手
        # （这条缺陷就是被吞成 RuntimeError 才发现不了的）。
        logger.warning("嵌入失败，本次入库回落到关键词检索：%s: %s", exc.__class__.__name__, str(exc)[:200])
        return EmbeddingResult(
            vectors=None,
            channel="keyword",
            reason=f"嵌入服务不可用（{exc.__class__.__name__}: {str(exc)[:120]}），已回落到关键词检索",
        )


def _batch_outcome(
    client: httpx.Client, settings, batch: list[str], index: int, tolerate_partial: bool
) -> list[list[float]] | str:
    """一批的结果；容忍局部失败时把异常转成原因字符串，不中断其余批次。"""

    try:
        return _embed_batch(client, settings, batch, index)
    except Exception as exc:  # noqa: BLE001
        if not tolerate_partial:
            raise
        logger.warning("第 %s 批嵌入失败（%s），该批留空继续：%s", index + 1, exc.__class__.__name__, str(exc)[:160])
        return f"第 {index + 1} 批：{exc.__class__.__name__}: {str(exc)[:80]}"


def _embed_batch(client: httpx.Client, settings, batch: list[str], index: int) -> list[list[float]]:
    response = _post_with_retry(client, settings, batch, index + 1)
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}（第 {index + 1} 批）：{response.text[:120]}")
    body = response.json()
    rows = sorted(body.get("data", []), key=lambda item: item.get("index", 0))
    part = [list(map(float, row["embedding"])) for row in rows]
    if len(part) != len(batch):
        raise RuntimeError(f"嵌入数量与输入不一致（第 {index + 1} 批：{len(part)}/{len(batch)}）")
    return part


def _post_with_retry(client: httpx.Client, settings, batch: list[str], index: int):
    """对 429/5xx/超时做有限重试；参数错误不重试。"""

    url = f"{settings.embedding_base_url.rstrip('/')}/embeddings"
    headers = {
        "Authorization": f"Bearer {settings.embedding_api_key}",
        "Content-Type": "application/json",
    }
    payload = {"model": settings.llm_embedding_model, "input": batch}
    last: Exception | None = None
    for attempt in range(3):
        try:
            response = client.post(url, json=payload, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
            continue
        if response.status_code not in RETRY_STATUS:
            return response
        last = RuntimeError(f"HTTP {response.status_code}")
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"第 {index} 批重试 3 次仍失败：{last}")


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def tokenize(text: str) -> list[str]:
    value = str(text or "").lower()
    tokens = [token for token in TOKEN_RE.findall(value) if len(token) > 1]
    cjk_chars = CJK_RE.findall(value)
    tokens.extend("".join(cjk_chars[i : i + 2]) for i in range(max(0, len(cjk_chars) - 1)))
    if len(cjk_chars) == 1:
        tokens.append(cjk_chars[0])
    return tokens
