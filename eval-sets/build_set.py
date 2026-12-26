r"""生成并自检金标准评测集：语料 Markdown + 120 题 JSONL。

自检三条，任何一条不成立就报错退出（不做「大致没问题」的交付）：
1. 每道有答案题的标准答案，必须 100% 覆盖它自己声明的 facts；
2. 每条 fact 必须真的出现在对应的语料正文里（归一化后子串匹配）；
3. 问题里不得出现所属文档的标题，否则测的就是"照着标题抄"。

用法：
    <ruopu>\.venv\Scripts\python.exe build_set.py
或用任意装了后端依赖的解释器，并把 ruopu/backend 放进 PYTHONPATH。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# HERE = automation-results/eval-sets；工程在同级的 ruopu/
HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent / "ruopu" / "backend"
sys.path.insert(0, str(BACKEND))

from app.services.eval_suite import _norm, coverage  # noqa: E402

from corpus_docs import DOCS  # noqa: E402
from gold_items import ITEMS, NEGATIVES  # noqa: E402

CORPUS_DIR = HERE / "corpus"
OUT = HERE / "enterprise-policy-gold-120.jsonl"


def main() -> int:
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    bodies = {}
    for slug, title, body in DOCS:
        path = CORPUS_DIR / f"{slug}.md"
        path.write_text(body, encoding="utf-8")
        bodies[title] = body

    problems: list[str] = []
    rows: list[dict] = []
    seen_questions: set[str] = set()
    per_doc: dict[str, int] = {}

    for question, answer, facts, document, ref in ITEMS:
        key = _norm(question)
        if key in seen_questions:
            problems.append(f"重复问题：{question}")
        seen_questions.add(key)
        if document not in bodies:
            problems.append(f"未知文档：{document}（问题：{question}）")
            continue
        per_doc[document] = per_doc.get(document, 0) + 1
        title_norm = _norm(document)
        if title_norm and title_norm in key:
            problems.append(f"问题里带了文档标题：{question}")
        result = coverage(answer, facts)
        if result["ratio"] < 1.0:
            problems.append(
                f"标准答案未覆盖全部事实（{result['ratio']}）：{question} 缺少 {result['missing']}"
            )
        body = _norm(bodies[document])
        for fact in facts:
            if _norm(fact) not in body:
                problems.append(f"事实不在语料正文里：{fact}（{document} / {question}）")
        rows.append(
            {
                "question": question,
                "answer": answer,
                "facts": facts,
                "document": document,
                "source_ref": ref,
                "kind": "positive",
            }
        )

    for question in NEGATIVES:
        key = _norm(question)
        if key in seen_questions:
            problems.append(f"重复问题：{question}")
        seen_questions.add(key)
        rows.append(
            {
                "question": question,
                "document": "",
                "source_ref": "",
                "kind": "negative",
            }
        )

    if problems:
        print(f"自检失败，{len(problems)} 项：")
        for item in problems:
            print(" -", item)
        return 1

    with OUT.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"corpus: {len(DOCS)} 篇 -> {CORPUS_DIR}")
    print(f"items: {len(rows)}（positive {len(ITEMS)} / negative {len(NEGATIVES)}）")
    print(f"written: {OUT}  {OUT.stat().st_size} bytes")
    print("每篇题量：", ", ".join(f"{name}={count}" for name, count in per_doc.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
