"""金标准评测：导入校验、事实打分与端到端跑分。

离线环境下模型走桩通道，所以这里只验证「链路与口径」：
事实打分是纯函数、导入失败要整批拒绝、跑分落库带 judge_mode。
真实模型下的答案质量由 scripts/run_gold_eval.py 单独实测。
"""

from __future__ import annotations

import json

import pytest

from app.core.errors import ValidationError
from app.services import eval_suite
from tests.conftest import auth_headers, register_tenant

DOC = (
    "# 资金支付与账期管理办法\n\n"
    "第一条 标准付款账期为发票签收后 45 个自然日。\n\n"
    "第二条 预付款比例不得超过合同总额的 30%，超过 50 万元的须提供等额银行保函。\n\n"
    "第三条 逾期付款按日万分之五计收违约金。\n"
)


def _tenant(client, email: str = "gold@acme.test"):
    owner = register_tenant(client, email=email, tenant_name="金标准租户")
    return owner, auth_headers(owner)


def _doc(client, headers, title: str = "资金支付与账期管理办法") -> dict:
    response = client.post(
        "/api/knowledge/text",
        headers=headers,
        json={"title": title, "content": DOC, "source_type": "md"},
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- 打分口径
def test_fact_score_three_levels():
    answer = "标准账期是发票签收后 45 个自然日，逾期按日万分之五计违约金。"
    assert eval_suite.fact_score(answer, "45 个自然日")[0] == 1.0
    assert eval_suite.fact_score(answer, "万分之五")[0] == 1.0
    # 只有数字对上、措辞不同：记半分，不当作完全命中
    score, mode = eval_suite.fact_score("标准账期是 45 天。", "45 个自然日")
    assert (score, mode) == (0.5, "numbers-only")
    assert eval_suite.fact_score(answer, "30%")[0] == 0.0


def test_coverage_reports_missing_and_partial():
    result = eval_suite.coverage("账期 45 天。", ["45 个自然日", "30%"])
    assert result["ratio"] == 0.25
    assert result["partial"] == ["45 个自然日"]
    assert result["missing"] == ["30%"]


def test_looks_refused():
    assert eval_suite.looks_refused("知识库中没有相关信息。")
    assert not eval_suite.looks_refused("标准付款账期为 45 个自然日。")


# ---------------------------------------------------------------- 导入校验
def test_normalize_items_rejects_incomplete_positive():
    with pytest.raises(ValidationError):
        eval_suite.normalize_items([{"question": "账期是多少天？", "facts": ["45 个自然日"]}])
    with pytest.raises(ValidationError):
        eval_suite.normalize_items(
            [{"question": "账期是多少天？", "answer": "45 个自然日", "document": "x"}]
        )


def test_normalize_items_drops_answer_for_negative():
    items = eval_suite.normalize_items(
        [{"question": "明年的预算是多少？", "kind": "negative", "answer": "不该保留"}]
    )
    assert items[0]["answer"] == ""
    assert items[0]["facts"] == []


def test_import_rejects_unknown_document(client):
    _, headers = _tenant(client, "gold-unknown@acme.test")
    _doc(client, headers)
    response = client.post(
        "/api/knowledge/eval/import",
        headers=headers,
        json={
            "name": "缺文档的集",
            "items": [
                {
                    "question": "预付款上限是多少？",
                    "answer": "不超过 30%。",
                    "facts": ["30%"],
                    "document": "不存在的制度",
                }
            ],
        },
    )
    assert response.status_code == 422, response.text
    assert "找不到" in response.text


def test_import_resolves_by_title_and_dedupes(client):
    _, headers = _tenant(client, "gold-import@acme.test")
    _doc(client, headers)
    payload = {
        "name": "付款制度金标准",
        "corpus_note": "自建语料，10 篇制度，人工标注",
        "items": [
            {
                "question": "标准付款账期是多少天？",
                "answer": "45 个自然日。",
                "facts": ["45 个自然日"],
                "document": "资金支付与账期管理办法",
                "source_ref": "第一条",
            },
            {
                "question": "标准付款账期是多少天？",
                "answer": "45 个自然日。",
                "facts": ["45 个自然日"],
                "document": "资金支付与账期管理办法",
            },
            {"question": "公司明年的营收目标是多少？", "kind": "negative"},
        ],
    }
    response = client.post("/api/knowledge/eval/import", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["questions"] == 2  # 一条重复被去掉
    assert body["duplicates_dropped"] == 1
    assert body["positives"] == 1 and body["negatives"] == 1
    assert body["source"] == "imported"


def test_import_file_accepts_jsonl(client):
    _, headers = _tenant(client, "gold-file@acme.test")
    _doc(client, headers)
    line = json.dumps(
        {
            "question": "逾期付款违约金怎么算？",
            "answer": "按日万分之五计收。",
            "facts": ["万分之五"],
            "document": "资金支付与账期管理办法",
        },
        ensure_ascii=False,
    )
    response = client.post(
        "/api/knowledge/eval/import-file",
        headers=headers,
        data={"name": "JSONL 导入", "corpus_note": "unit"},
        files={"file": ("gold.jsonl", line.encode("utf-8"), "application/jsonl")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["questions"] == 1


def test_parse_payload_supports_csv():
    csv_text = (
        "question,answer,facts,document,kind\n"
        "账期多久？,45 个自然日,45 个自然日;账期,资金支付与账期管理办法,positive\n"
    )
    items = eval_suite.parse_payload(csv_text)
    assert items[0]["question"] == "账期多久？"
    normalized = eval_suite.normalize_items(items)
    assert normalized[0]["facts"] == ["45 个自然日", "账期"]


# ---------------------------------------------------------------- 端到端跑分
def test_benchmark_scores_and_persists(client):
    _, headers = _tenant(client, "gold-run@acme.test")
    _doc(client, headers)
    created = client.post(
        "/api/knowledge/eval/import",
        headers=headers,
        json={
            "name": "跑分集",
            "items": [
                {
                    "question": "标准付款账期是多少天？",
                    "answer": "45 个自然日。",
                    "facts": ["45 个自然日"],
                    "document": "资金支付与账期管理办法",
                },
                {"question": "公司明年的营收目标是多少？", "kind": "negative"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    set_id = created.json()["id"]

    run = client.post(
        f"/api/knowledge/eval/{set_id}/benchmark",
        headers=headers,
        json={"with_answer": True},
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["judge_mode"] == "fact-coverage"
    assert body["questions"] == 2
    assert 0.0 <= body["answer_accuracy"] <= 1.0
    assert 0.0 <= body["refusal_accuracy"] <= 1.0
    assert body["channels"]  # 桩通道也要如实记通道

    runs = client.get(f"/api/knowledge/eval/runs?set_id={set_id}", headers=headers)
    assert runs.status_code == 200, runs.text
    assert runs.json()[0]["judge_mode"] == "fact-coverage"
    assert "answer_accuracy" in runs.json()[0]

    # 整集跑分是分钟级操作：客户端超时后必须能凭 run_id 取回已落库的结果。
    run_id = runs.json()[0]["id"]
    detail = client.get(f"/api/knowledge/eval/runs/{run_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["id"] == run_id
    assert len(body["details"]) == 2
    assert body["details"][0]["question"]
