"""金标准评测：导入外部题库、端到端作答、按事实覆盖率打分。

与 `rag.create_eval_set` / `rag.run_eval` 的分工：
- 那两条是「合成题 + 文档级召回」，用于无题库时的回归对比；
- 这里是「真实题库 + 标准答案」，用于验收：题目由业务方标注，标准答案可逐条核对。

三个刻意的取舍：
1. **文档指向必须能解析**。导入时若某题的参考文档在租户内找不到，整批拒绝并列出缺失项；
   静默丢弃会让「召回率 100%」变成一句空话。
2. **按事实打分，不按文本相似度**。标准答案换一种说法仍是正确的，整段相似度会误杀；
   反之漏掉关键数字必须扣分。所以把标准答案拆成若干「必须出现的事实」逐条比对。
3. **拒答题必须真拒**。语料外的问题若检索到强相关片段（词面相近但答不了），
   只有答案里明确说「没有相关信息」才算通过——这道口径决定了平台敢不敢上生产。
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationError
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.knowledge import Document
from app.models.rag import EvalItem, EvalRun, EvalSet
from app.services import model_gateway
from app.services import rag as rag_service

KINDS = ("positive", "negative")
# 拒答的判定词：模型被要求「答不了就说不知道」，但这几种说法都算合理拒答。
REFUSAL_MARKERS = (
    "没有相关信息",
    "没有找到",
    "未提及",
    "无法回答",
    "无法确定",
    "知识库中没有",
    "资料中没有",
    "不清楚",
    "不知道",
)
_PUNCT_RE = re.compile(r"[\s\u3000，。、；：！？（）【】《》“”‘’·,.;:!?()\[\]\"'<>—\-_/\\|]+")
_DIGIT_RE = re.compile(r"\d+(?:\.\d+)?")


def _norm(text: str) -> str:
    """归一化：去掉空白与中英标点，全角数字转半角，便于做子串判定。"""

    value = str(text or "")
    table = str.maketrans("０１２３４５６７８９．", "0123456789.")
    return _PUNCT_RE.sub("", value.translate(table)).lower()


def fact_score(answer: str, fact: str) -> tuple[float, str]:
    """单条事实的命中判定：1.0 命中；0.5 仅数字命中；0 未命中。

    0.5 这一档是刻意留的：模型常把「45 个自然日」写成「45 天」，
    数字对但措辞变了。既不能算完全命中（口径可能被改写），也不能算错（事实没错）。
    明细里会标明是哪一档，便于人工复核。
    """

    target = _norm(fact)
    body = _norm(answer)
    if not target:
        return 0.0, "empty"
    if target in body:
        return 1.0, "exact"
    numbers = _DIGIT_RE.findall(target)
    if numbers and all(number in body for number in numbers):
        return 0.5, "numbers-only"
    return 0.0, "miss"


def coverage(answer: str, facts: list[str]) -> dict:
    """答案对金标准事实的覆盖情况。"""

    if not facts:
        return {"ratio": 0.0, "hits": [], "missing": [], "partial": []}
    total = 0.0
    hits: list[str] = []
    missing: list[str] = []
    partial: list[str] = []
    for fact in facts:
        score, mode = fact_score(answer, fact)
        total += score
        if mode == "exact":
            hits.append(fact)
        elif mode == "numbers-only":
            partial.append(fact)
        else:
            missing.append(fact)
    return {
        "ratio": round(total / len(facts), 4),
        "hits": hits,
        "partial": partial,
        "missing": missing,
    }


def looks_refused(answer: str) -> bool:
    body = _norm(answer)
    return any(_norm(marker) in body for marker in REFUSAL_MARKERS)


# ---------------------------------------------------------------- 导入
def _document_index(session: Session, tenant_id: str) -> dict[str, str]:
    """标题/文件名 → 文档 id。导入时用它把「参考文档」解析成真实 id。"""

    index: dict[str, str] = {}
    rows = session.scalars(select(Document).where(Document.tenant_id == tenant_id))
    for row in rows:
        index[row.id] = row.id
        for key in (row.title, row.filename):
            value = str(key or "").strip()
            if value:
                index.setdefault(value.lower(), row.id)
    return index


def normalize_items(raw_items: list[dict]) -> list[dict]:
    """把外部题库规整成统一结构，并做逐条校验。

    校验失败一律整批拒绝并指明第几条、错在哪：导入一半的题库比不导入更糟，
    因为指标看起来是完整的，实际少了几十道题。
    """

    if not raw_items:
        raise ValidationError("题库为空：至少需要 1 道题")
    items: list[dict] = []
    for index, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            raise ValidationError(f"第 {index} 条不是对象")
        question = str(raw.get("question") or "").strip()
        if len(question) < 4:
            raise ValidationError(f"第 {index} 条缺少问题（至少 4 个字符）")
        kind = str(raw.get("kind") or "").strip().lower()
        if not kind:
            kind = "negative" if raw.get("must_refuse") else "positive"
        if kind not in KINDS:
            raise ValidationError(f"第 {index} 条 kind 只能是 positive 或 negative")
        answer = str(raw.get("answer") or raw.get("expected_answer") or "").strip()
        facts_raw = raw.get("facts") or raw.get("gold_facts") or []
        if isinstance(facts_raw, str):
            facts_raw = [part for part in re.split(r"[;；|\n]+", facts_raw) if part.strip()]
        if not isinstance(facts_raw, list):
            raise ValidationError(f"第 {index} 条 facts 必须是字符串数组")
        facts = [str(fact).strip() for fact in facts_raw if str(fact).strip()]
        if len(facts) > 12:
            raise ValidationError(f"第 {index} 条 facts 过多（上限 12 条）")
        for fact in facts:
            if len(fact) > 80:
                raise ValidationError(f"第 {index} 条有事实超过 80 字，请拆细")
        document = str(raw.get("document") or raw.get("doc") or "").strip()
        document_id = str(raw.get("document_id") or "").strip()
        source_ref = str(raw.get("source_ref") or "").strip()[:300]
        if kind == "positive":
            if not answer:
                raise ValidationError(f"第 {index} 条是有答案题，必须给标准答案")
            if not facts:
                raise ValidationError(f"第 {index} 条缺少 facts（评分靠事实覆盖，不能省）")
            if not (document or document_id):
                raise ValidationError(f"第 {index} 条缺少参考文档（document 或 document_id）")
        else:
            answer = ""
            facts = []
        items.append(
            {
                "question": question,
                "answer": answer,
                "facts": facts,
                "document": document,
                "document_id": document_id,
                "source_ref": source_ref,
                "kind": kind,
            }
        )
    return items


def import_eval_set(
    session: Session,
    *,
    name: str,
    raw_items: list[dict],
    corpus_note: str = "",
    source: str = "imported",
) -> dict:
    require_role(session, "admin")
    ctx = require(session)
    title = str(name or "").strip()
    if not title:
        raise ValidationError("请填写评测集名称")
    items = normalize_items(raw_items)
    index = _document_index(session, ctx.tenant_id)

    unresolved: list[str] = []
    seen: set[str] = set()
    duplicates = 0
    prepared: list[dict] = []
    for item in items:
        key = _norm(item["question"])
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        doc_id = item["document_id"] or index.get(item["document"].lower(), "")
        if item["kind"] == "positive":
            if not doc_id:
                unresolved.append(item["document"] or "(未指明文档)")
                continue
        prepared.append({**item, "resolved_doc_id": doc_id})

    if unresolved:
        preview = "、".join(sorted(set(unresolved))[:5])
        raise ValidationError(
            f"有 {len(set(unresolved))} 个参考文档在租户内找不到：{preview}。"
            "请先入库这些文档，或改用 document_id。"
        )

    row = EvalSet(
        id=new_id("evs"),
        tenant_id=ctx.tenant_id,
        name=title[:160],
        question_count=0,
        source=source,
        corpus_note=str(corpus_note or "").strip()[:2000],
        created_by=ctx.user_id or "",
    )
    session.add(row)
    session.flush()
    positives = 0
    negatives = 0
    for item in prepared:
        if item["kind"] == "positive":
            positives += 1
        else:
            negatives += 1
        session.add(
            EvalItem(
                id=new_id("evi"),
                tenant_id=ctx.tenant_id,
                set_id=row.id,
                question=item["question"][:600],
                expected_answer=item["answer"],
                expected_doc_ids=json.dumps(
                    [item["resolved_doc_id"]] if item["resolved_doc_id"] else []
                ),
                gold_facts=json.dumps(item["facts"], ensure_ascii=False),
                source_ref=item["source_ref"],
                kind=item["kind"],
            )
        )
    row.question_count = positives + negatives
    session.flush()

    from app.services import audit as audit_service

    audit_service.log(
        session,
        action="rag.eval.import",
        target=title,
        detail={
            "set_id": row.id,
            "questions": positives + negatives,
            "positives": positives,
            "negatives": negatives,
            "duplicates_dropped": duplicates,
            "source": source,
        },
    )
    return {
        "id": row.id,
        "name": row.name,
        "questions": positives + negatives,
        "positives": positives,
        "negatives": negatives,
        "duplicates_dropped": duplicates,
        "source": source,
    }


def parse_payload(text: str) -> list[dict]:
    """解析导入文件：JSON 数组、JSONL，或 CSV（表头 question,answer,facts,document,kind）。"""

    body = str(text or "").strip()
    if not body:
        raise ValidationError("导入内容为空")
    if body.startswith("["):
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"JSON 解析失败：{exc.msg}（第 {exc.lineno} 行）") from exc
        if not isinstance(data, list):
            raise ValidationError("JSON 顶层必须是数组")
        return data

    lines = [line for line in body.splitlines() if line.strip()]
    if lines and lines[0].lstrip().lower().startswith("question,"):
        reader = csv.DictReader(io.StringIO(body))
        return [dict(row) for row in reader]

    items: list[dict] = []
    for number, line in enumerate(lines, start=1):
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValidationError(f"第 {number} 行不是合法 JSON：{exc.msg}") from exc
    return items


# ---------------------------------------------------------------- 运行
def _prompt(question: str, context_text: str) -> list[dict]:
    system = (
        "你是企业知识库问答助手。只能依据下面提供的资料回答；"
        "资料里没有答案时，直接回答「知识库中没有相关信息」，不要猜测，不要使用外部知识。"
        "回答控制在 120 字以内，保留资料里的关键数字、比例、期限与责任角色。"
    )
    user = f"资料：\n{context_text}\n\n问题：{question}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _generate(session: Session, question: str, context_text: str) -> tuple[str, dict]:
    """调用平台模型通道作答；失败时返回空串与原因，不抛异常打断整批评测。"""

    started = time.monotonic()
    try:
        result = model_gateway.complete(
            session,
            _prompt(question, context_text),
            agent_key="eval",
            temperature=0.1,
            max_tokens=320,
        )
    except Exception as exc:  # noqa: BLE001
        return "", {"error": f"{exc.__class__.__name__}: {str(exc)[:160]}", "elapsed_ms": int((time.monotonic() - started) * 1000)}
    elapsed = int((time.monotonic() - started) * 1000)
    channel = result.get("channel")
    kind = channel.kind if hasattr(channel, "kind") else str((channel or {}).get("kind") or "")
    usage = result.get("usage") or {}
    return str(result.get("reply") or "").strip(), {
        "channel": kind,
        "usage": usage,
        "elapsed_ms": elapsed,
    }


def run_benchmark(
    session: Session,
    set_id: str,
    *,
    strategy_id: str | None = None,
    with_answer: bool = True,
    top_k: int = 5,
    limit: int = 0,
) -> dict:
    """跑一套金标准集。

    `with_answer=True` 走完整链路：检索 → 组装上下文 → 真实模型作答 → 事实覆盖打分。
    这是唯一能回答「客户问的问题，平台答得对不对」的口径；只算召回不含答案质量。
    """

    require_role(session, "admin")
    ctx = require(session)
    row = session.scalars(
        select(EvalSet).where(EvalSet.id == str(set_id), EvalSet.tenant_id == ctx.tenant_id)
    ).first()
    if not row:
        raise NotFound("评测集不存在")
    items = list(
        session.scalars(
            select(EvalItem)
            .where(EvalItem.tenant_id == ctx.tenant_id, EvalItem.set_id == row.id)
            .order_by(EvalItem.created_at)
        )
    )
    if not items:
        raise ValidationError("评测集没有题目")
    if limit and limit > 0:
        items = items[:limit]

    recall_hits = 0
    top1_hits = 0
    citation_hit = 0
    citation_total = 0
    refusal_hits = 0
    false_refusals = 0
    coverage_sum = 0.0
    coverage_items = 0
    strict_hits = 0
    latencies: list[int] = []
    details: list[dict] = []
    positives = [item for item in items if item.kind == "positive"]
    negatives = [item for item in items if item.kind == "negative"]
    channels: set[str] = set()

    for item in items:
        expected = set(json.loads(item.expected_doc_ids or "[]"))
        facts = [str(part) for part in json.loads(item.gold_facts or "[]") if str(part).strip()]
        started = time.monotonic()
        result = rag_service.search(
            session, item.question, top_k=top_k, strategy_id=strategy_id, with_rerank=True
        )
        top_docs = [hit["document_id"] for hit in result["hits"][:top_k]]
        search_ms = int((time.monotonic() - started) * 1000)
        decision_refused = result["decision"]["outcome"] == "refuse"
        entry: dict = {
            "question": item.question,
            "kind": item.kind,
            "top": top_docs[:3],
            "refused": decision_refused,
            # 拒答阈值标定要看得到具体分数：只给「拒了/没拒」没法判断阈值该调到多少。
            "top_score": result["decision"].get("top_score"),
            "threshold": result["decision"].get("threshold"),
            "coverage": result["decision"].get("coverage"),
            "similarity": result["decision"].get("similarity"),
            "verification_required": result["decision"].get("verification_required"),
            "search_ms": search_ms,
        }

        answer = ""
        gen: dict = {}
        if with_answer:
            if decision_refused:
                answer = result["decision"]["message"]
            else:
                context = rag_service.assemble_context(
                    session, result["hits"], token_budget=2000
                )
                answer, gen = _generate(session, item.question, context["text"])
            channels.add(str(gen.get("channel") or ("refused" if decision_refused else "unknown")))
            total_ms = search_ms + int(gen.get("elapsed_ms") or 0)
            latencies.append(total_ms)
            entry["answer"] = answer[:400]
            entry["latency_ms"] = total_ms
            entry["channel"] = str(gen.get("channel") or ("refused" if decision_refused else "unknown"))
            if gen.get("error"):
                entry["error"] = gen["error"]

        if item.kind == "positive":
            hit = bool(expected & set(top_docs))
            recall_hits += 1 if hit else 0
            # 参考文档排第一的比例：比「top-5 里有没有」更贴近实际体验，
            # 也解释了为什么引用精确率在单参考文档下天然只有 1/N。
            if top_docs and top_docs[0] in expected:
                top1_hits += 1
                entry["top1"] = True
            else:
                entry["top1"] = False
            citation_total += len(top_docs)
            citation_hit += sum(1 for doc in top_docs if doc in expected)
            entry["recall_hit"] = hit
            # 「有答案却拒答」是独立失败形态：检索到位但答案是「不知道」。
            # 不计入这个数，就会被笼统算成「答错」，看不出该修检索还是该修提示词。
            if decision_refused or (with_answer and looks_refused(answer)):
                false_refusals += 1
                entry["false_refusal"] = True
            if with_answer:
                result_cov = coverage(answer, facts)
                entry["coverage"] = result_cov["ratio"]
                entry["missing"] = result_cov["missing"][:5]
                coverage_sum += result_cov["ratio"]
                coverage_items += 1
                if result_cov["ratio"] >= 1.0 and hit:
                    strict_hits += 1
        else:
            refused = decision_refused or (with_answer and looks_refused(answer))
            refusal_hits += 1 if refused else 0
            entry["refused"] = refused
        details.append(entry)

    recall5 = round(recall_hits / max(1, len(positives)), 4)
    top1_rate = round(top1_hits / max(1, len(positives)), 4)
    citation_precision = round(citation_hit / max(1, citation_total), 4)
    refusal_accuracy = round(refusal_hits / max(1, len(negatives)), 4)
    answer_accuracy = round(coverage_sum / max(1, coverage_items), 4)
    strict_accuracy = round(strict_hits / max(1, len(positives)), 4)
    avg_latency = int(sum(latencies) / len(latencies)) if latencies else 0
    judge_mode = "fact-coverage" if with_answer else "retrieval-only"

    run = EvalRun(
        id=new_id("evr"),
        tenant_id=ctx.tenant_id,
        set_id=row.id,
        strategy_id=str(strategy_id or "")[:64],
        recall5=recall5,
        citation_precision=citation_precision,
        refusal_accuracy=refusal_accuracy,
        answer_accuracy=answer_accuracy,
        judge_mode=judge_mode,
        avg_latency_ms=avg_latency,
        details=json.dumps(details[:200], ensure_ascii=False),
        status="completed",
        created_by=ctx.user_id or "",
    )
    session.add(run)
    session.flush()

    from app.services import audit as audit_service

    audit_service.log(
        session,
        action="rag.eval.benchmark",
        target=row.name,
        detail={
            "set_id": row.id,
            "run_id": run.id,
            "questions": len(items),
            "recall5": recall5,
            "answer_accuracy": answer_accuracy,
            "refusal_accuracy": refusal_accuracy,
            "judge_mode": judge_mode,
        },
    )

    worst = sorted(
        [entry for entry in details if entry.get("coverage") is not None and entry.get("coverage", 1) < 1.0],
        key=lambda entry: entry.get("coverage", 0),
    )[:8]
    return {
        "run_id": run.id,
        "set_id": row.id,
        "set_name": row.name,
        "questions": len(items),
        "positives": len(positives),
        "negatives": len(negatives),
        "recall5": recall5,
        "top1_rate": top1_rate,
        "citation_precision": citation_precision,
        "answer_accuracy": answer_accuracy,
        "strict_accuracy": strict_accuracy,
        "false_refusals": false_refusals,
        "refusal_accuracy": refusal_accuracy,
        "avg_latency_ms": avg_latency,
        "judge_mode": judge_mode,
        "channels": sorted(channel for channel in channels if channel),
        "source": row.source,
        "corpus_note": row.corpus_note,
        "worst": worst,
        "note": (
            "答案正确率 = 金标准事实被答案覆盖的比例（0.5 表示只有数字对上、措辞不同）；"
            "严格通过 = 事实全中且召回命中参考文档。"
        ),
    }


def list_runs(session: Session, set_id: str = "") -> list[dict]:
    require_role(session, "member")
    ctx = require(session)
    stmt = select(EvalRun).where(EvalRun.tenant_id == ctx.tenant_id)
    if set_id:
        stmt = stmt.where(EvalRun.set_id == str(set_id))
    rows = session.scalars(stmt.order_by(EvalRun.created_at.desc()).limit(20))
    return [
        {
            "id": row.id,
            "set_id": row.set_id,
            "strategy_id": row.strategy_id,
            "recall5": row.recall5,
            "citation_precision": row.citation_precision,
            "answer_accuracy": row.answer_accuracy,
            "refusal_accuracy": row.refusal_accuracy,
            "judge_mode": row.judge_mode,
            "avg_latency_ms": row.avg_latency_ms,
            "status": row.status,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def get_run(session: Session, run_id: str) -> dict:
    """读取一次评测运行的完整结果（含逐题明细）。

    存在的理由：整集跑分是分钟级操作，客户端连接可能先超时；结果已经落库，
    必须能凭 run_id 取回来，否则「跑完了但拿不到」等于白跑。
    """

    require_role(session, "member")
    ctx = require(session)
    row = session.scalars(
        select(EvalRun).where(EvalRun.id == str(run_id), EvalRun.tenant_id == ctx.tenant_id)
    ).first()
    if not row:
        raise NotFound("评测运行不存在")
    return {
        "id": row.id,
        "set_id": row.set_id,
        "strategy_id": row.strategy_id,
        "recall5": row.recall5,
        "citation_precision": row.citation_precision,
        "answer_accuracy": row.answer_accuracy,
        "refusal_accuracy": row.refusal_accuracy,
        "judge_mode": row.judge_mode,
        "avg_latency_ms": row.avg_latency_ms,
        "status": row.status,
        "created_at": row.created_at.isoformat(),
        "details": json.loads(row.details or "[]"),
    }
