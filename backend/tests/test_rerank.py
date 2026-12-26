"""重排：规则模式、模型模式、失败回落与持久化。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.rag import RerankResult
from app.services import rerank as rerank_service
from tests.conftest import auth_headers, register_tenant, tenant_session


def _tenant(client, email: str):
    owner = register_tenant(client, email=email, tenant_name="重排租户")
    return owner, auth_headers(owner)


def _ingest(client, headers, title: str, content: str) -> dict:
    response = client.post("/api/knowledge/text", headers=headers, json={"title": title, "content": content})
    assert response.status_code == 200, response.text
    return response.json()


def _docs(client, headers):
    # A 与查询词面高度重合（规则/关键词会把 A 排前），B 才是真正该看的
    _ingest(client, headers, "供应商比价办法", "采购比价 采购比价 供应商比价 询价 报价单 采购比价流程")
    _ingest(client, headers, "供应商准入评审", "供应商资质审核 现场评审 合规文件 准入条件")


def _rerank(client, headers, mode: str, query: str = "采购比价怎么选供应商"):
    response = client.post(
        "/api/knowledge/search/rerank",
        headers=headers,
        json={"query": query, "top_k": 5, "mode": mode},
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------- 解析

def test_parse_scores_accepts_numbers_and_ids():
    mapping = {"1": "chk_a", "2": "chk_b"}
    scores = rerank_service.parse_scores(
        '{"scores":[{"id":"1","score":0.2},{"id":"chk_b","score":1.7}]}', mapping
    )
    assert scores["chk_a"] == 0.2
    # 越界分数被夹到 0..1，而不是原样采信
    assert scores["chk_b"] == 1.0


def test_parse_scores_rejects_garbage():
    with pytest.raises(ValueError):
        rerank_service.parse_scores("我无法判断", {"1": "chk_a"})


# ---------------------------------------------------------------- 模式

def test_rules_mode_keeps_similarity_order(client):
    _owner, headers = _tenant(client, "rr-rules@acme.test")
    _docs(client, headers)
    body = _rerank(client, headers, "rules")
    assert body["mode"] == "rule+similarity"
    assert body["hits"][0]["title"] == "供应商比价办法"
    assert body["hits"][0]["model_score"] == 0.0
    assert body["rerank_meta"]["mode"] == "rules"


def test_model_mode_can_reorder_and_persists(client, monkeypatch):
    owner, headers = _tenant(client, "rr-model@acme.test")
    _docs(client, headers)

    def fake_scores(_session, _query, hits):
        scores = {
            hit["chunk_id"]: (0.95 if "准入" in hit["title"] else 0.05) for hit in hits
        }
        return scores, {"mode": "model", "applied": True, "model": "fake-reranker", "usage": {}}

    monkeypatch.setattr(rerank_service, "score_hits", fake_scores)
    body = _rerank(client, headers, "model")

    assert body["mode"] == "model+similarity"
    assert body["rerank_meta"]["applied"] is True
    assert body["hits"][0]["title"] == "供应商准入评审"
    assert body["hits"][0]["model_score"] > 0.9

    with tenant_session(owner["tenant"]["id"]) as session:
        rows = list(session.scalars(select(RerankResult).where(RerankResult.rerank_mode == "model")))
    assert rows, "模型重排结果应落库"
    assert any(row.model_score > 0.9 for row in rows), [row.model_score for row in rows]


def test_model_failure_falls_back_to_rules(client, monkeypatch):
    _owner, headers = _tenant(client, "rr-fallback@acme.test")
    _docs(client, headers)

    def boom(_session, _query, _hits):
        raise RuntimeError("上游不可用")

    monkeypatch.setattr(rerank_service, "score_hits", boom)
    body = _rerank(client, headers, "model")

    assert body["mode"] == "rule+similarity"
    assert body["rerank_meta"]["applied"] is False
    assert "上游不可用" in body["rerank_meta"]["reason"]
    # 回落时必须仍返回结果，而不是报错或返回空
    assert body["hits"]


def test_invalid_mode_is_rejected(client):
    _owner, headers = _tenant(client, "rr-bad@acme.test")
    _docs(client, headers)
    response = client.post(
        "/api/knowledge/search/rerank",
        headers=headers,
        json={"query": "采购比价", "mode": "gpt"},
    )
    assert response.status_code == 422, response.text
    assert "重排模式" in response.text
