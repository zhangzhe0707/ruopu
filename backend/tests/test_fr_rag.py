"""FR-RAG-001..014 验收：每条一个正常用例 + 一个异常用例。

命名固定为 test_fr_rag_<序号>_normal / _invalid，供 tmp/fr-acceptance/check_fr.py 静态识别。
"""

from __future__ import annotations

from app.services import rag as rag_service
from tests.conftest import auth_headers, register_tenant


def _tenant(client, email: str, name: str = "RAG 租户"):
    owner = register_tenant(client, email=email, tenant_name=name)
    return owner, auth_headers(owner)


def _ingest(client, headers, title: str, content: str) -> dict:
    response = client.post("/api/knowledge/text", headers=headers, json={"title": title, "content": content})
    assert response.status_code == 200, response.text
    return response.json()


def _base(client, headers, name: str, **extra) -> dict:
    response = client.post("/api/knowledge/bases", headers=headers, json={"name": name, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def _strategy(client, headers, name: str = "s1", **extra) -> dict:
    response = client.post("/api/knowledge/search/strategies", headers=headers, json={"name": name, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def _audit_actions(client, headers, keyword: str) -> list[str]:
    body = client.get("/api/audit", headers=headers, params={"q": keyword}).json()
    rows = body["items"] if isinstance(body, dict) else body
    return [row.get("action", "") for row in rows]


def _member(client, headers, email: str) -> dict:
    response = client.post(
        "/api/admin/members",
        headers=headers,
        json={"email": email, "role": "member", "display_name": "成员", "password": "Passw0rd!2026"},
    )
    assert response.status_code in (200, 201), response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "Passw0rd!2026"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


# ---------------------------------------------------------------- FR-RAG-001
def test_fr_rag_001_normal(client):
    owner, headers = _tenant(client, "rag001@acme.test")
    base = _base(client, headers, "制度库", department="人力", classification="internal")
    assert base["id"].startswith("kbs")
    assert base["document_count"] == 0
    listed = client.get("/api/knowledge/bases", headers=headers).json()
    assert [row["name"] for row in listed] == ["制度库"]
    assert "kb.create" in _audit_actions(client, headers, "kb.create")


def test_fr_rag_001_invalid(client):
    owner, headers = _tenant(client, "rag001b@acme.test")
    _base(client, headers, "重复库")
    duplicate = client.post("/api/knowledge/bases", headers=headers, json={"name": "重复库"})
    assert duplicate.status_code == 409, duplicate.text
    bad = client.post("/api/knowledge/bases", headers=headers, json={"name": "密级错误", "classification": "top"})
    assert bad.status_code == 422, bad.text


# ---------------------------------------------------------------- FR-RAG-002
def test_fr_rag_002_normal(client):
    owner, headers = _tenant(client, "rag002@acme.test")
    base = _base(client, headers, "策略库")
    response = client.put(
        f"/api/knowledge/bases/{base['id']}/chunk-strategy",
        headers=headers,
        json={"max_chars": 500, "overlap": 80, "min_chunk": 30, "splitter": "paragraph"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 1
    fetched = client.get(f"/api/knowledge/bases/{base['id']}/chunk-strategy", headers=headers).json()
    assert fetched["max_chars"] == 500 and fetched["overlap"] == 80
    assert "kb.chunk_strategy.update" in _audit_actions(client, headers, "kb.chunk_strategy")


def test_fr_rag_002_invalid(client):
    owner, headers = _tenant(client, "rag002b@acme.test")
    base = _base(client, headers, "策略库2")
    bad_overlap = client.put(
        f"/api/knowledge/bases/{base['id']}/chunk-strategy",
        headers=headers,
        json={"max_chars": 200, "overlap": 200},
    )
    assert bad_overlap.status_code == 422, bad_overlap.text
    bad_splitter = client.put(
        f"/api/knowledge/bases/{base['id']}/chunk-strategy",
        headers=headers,
        json={"splitter": "magic"},
    )
    assert bad_splitter.status_code == 422, bad_splitter.text


# ---------------------------------------------------------------- FR-RAG-003
def test_fr_rag_003_normal(client):
    owner, headers = _tenant(client, "rag003@acme.test")
    document = _ingest(client, headers, "差旅制度", "出差结束后 15 个工作日内提交报销单。")
    response = client.put(
        f"/api/knowledge/documents/{document['id']}/tags",
        headers=headers,
        json={"tags": ["财务", "差旅", "差旅"], "source": "manual"},
    )
    assert response.status_code == 200, response.text
    tags = [row["tag"] for row in response.json()]
    assert tags == ["差旅", "财务"] or set(tags) == {"差旅", "财务"}
    assert "doc.tag.update" in _audit_actions(client, headers, "doc.tag.update")


def test_fr_rag_003_invalid(client):
    owner, headers = _tenant(client, "rag003b@acme.test")
    document = _ingest(client, headers, "标签文档", "内容")
    empty = client.put(f"/api/knowledge/documents/{document['id']}/tags", headers=headers, json={"tags": ["  "]} )
    assert empty.status_code == 422, empty.text
    missing = client.put("/api/knowledge/documents/doc_missing/tags", headers=headers, json={"tags": ["x"]})
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- FR-RAG-004
def test_fr_rag_004_normal(client):
    owner, headers = _tenant(client, "rag004@acme.test")
    first = client.post(
        "/api/knowledge/embedding-models",
        headers=headers,
        json={"name": "bge-m3", "dimension": 1024, "batch_size": 32, "is_default": True},
    )
    assert first.status_code == 200, first.text
    assert first.json()["is_default"] is True
    second = client.post(
        "/api/knowledge/embedding-models",
        headers=headers,
        json={"name": "text-embedding-3", "dimension": 1536, "is_default": True},
    )
    assert second.status_code == 200, second.text
    listed = client.get("/api/knowledge/embedding-models", headers=headers).json()
    assert sum(1 for row in listed if row["is_default"]) == 1
    assert "kb.embedding_model.update" in _audit_actions(client, headers, "kb.embedding_model")


def test_fr_rag_004_invalid(client):
    owner, headers = _tenant(client, "rag004b@acme.test")
    bad_dimension = client.post(
        "/api/knowledge/embedding-models", headers=headers, json={"name": "x", "dimension": 99999}
    )
    assert bad_dimension.status_code == 422, bad_dimension.text
    bad_batch = client.post(
        "/api/knowledge/embedding-models", headers=headers, json={"name": "y", "batch_size": 0}
    )
    assert bad_batch.status_code == 422, bad_batch.text


# ---------------------------------------------------------------- FR-RAG-005
def test_fr_rag_005_normal(client):
    owner, headers = _tenant(client, "rag005@acme.test")
    base = _base(client, headers, "重建库")
    document = _ingest(client, headers, "重建文档", "第一段内容。\n\n第二段内容，用于验证重建。")
    client.post(f"/api/knowledge/bases/{base['id']}/documents/{document['id']}", headers=headers)
    client.put(
        f"/api/knowledge/bases/{base['id']}/chunk-strategy",
        headers=headers,
        json={"max_chars": 200, "overlap": 40},
    )
    response = client.post(f"/api/knowledge/bases/{base['id']}/reindex", headers=headers)
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["status"] == "succeeded" and job["progress"] == 100
    assert job["total"] >= 1
    detail = client.get(f"/api/knowledge/index-jobs/{job['id']}", headers=headers).json()
    assert "重切分" in detail["note"]
    assert "kb.reindex" in _audit_actions(client, headers, "kb.reindex")


def test_fr_rag_005_invalid(client):
    owner, headers = _tenant(client, "rag005b@acme.test")
    missing = client.post("/api/knowledge/bases/kbs_missing/reindex", headers=headers)
    assert missing.status_code == 404, missing.text
    job_missing = client.get("/api/knowledge/index-jobs/idx_missing", headers=headers)
    assert job_missing.status_code == 404, job_missing.text


# ---------------------------------------------------------------- FR-RAG-006
def test_fr_rag_006_normal(client):
    owner, headers = _tenant(client, "rag006@acme.test")
    _ingest(client, headers, "报销制度", "差旅报销需要 15 个工作日内提交。")
    _ingest(client, headers, "年假制度", "年假每年 10 天，提前 3 天申请。")
    strategy = _strategy(client, headers, "融合", keyword_weight=0.7, vector_weight=0.3, min_score=0.1)
    result = client.post(
        "/api/knowledge/search", headers=headers, json={"query": "报销提交期限", "strategy_id": strategy["id"]}
    ).json()
    assert result["channel"] == "keyword", result
    assert result["fusion"]["keyword_candidates"] >= 1
    assert result["fusion"]["keyword_weight"] == 0.7
    assert result["hits"] and 0 <= result["hits"][0]["score"] <= 1
    assert result["hits"][0]["matched_by"] in {"keyword", "both", "vector"}

    # 双路加权融合的数学：关键词归一化后乘权重，同一分块命中两路则相加并标 both
    fused = rag_service.fuse(
        {"c1": 2.0, "c2": 1.0}, {"c2": 1.0, "c3": 1.0}, keyword_weight=0.7, vector_weight=0.3, limit=5
    )
    by_id = {chunk_id: (score, matched) for chunk_id, score, matched in fused}
    assert abs(by_id["c1"][0] - 0.7) < 1e-6 and by_id["c1"][1] == "keyword"
    assert abs(by_id["c2"][0] - (0.5 * 0.7 + 1.0 * 0.3)) < 1e-6 and by_id["c2"][1] == "both"
    assert abs(by_id["c3"][0] - 0.3) < 1e-6 and by_id["c3"][1] == "vector"
    assert [chunk_id for chunk_id, _, _ in fused][0] == "c1"
    # 只有一路可用时把该路权重重标为 1，避免整体分数被压低
    single = rag_service.fuse({"c1": 1.0}, {}, keyword_weight=0.5, vector_weight=0.5, limit=3)
    assert abs(single[0][1] - 1.0) < 1e-6


def test_fr_rag_006_invalid(client):
    owner, headers = _tenant(client, "rag006b@acme.test")
    zero = client.post(
        "/api/knowledge/search/strategies",
        headers=headers,
        json={"name": "零权重", "keyword_weight": 0, "vector_weight": 0},
    )
    assert zero.status_code == 422, zero.text
    over = client.post(
        "/api/knowledge/search/strategies",
        headers=headers,
        json={"name": "越界", "keyword_weight": 1.5, "vector_weight": 0.5},
    )
    assert over.status_code == 422, over.text
    empty_query = client.post("/api/knowledge/search", headers=headers, json={"query": "  "})
    assert empty_query.status_code == 422, empty_query.text


# ---------------------------------------------------------------- FR-RAG-007
def test_fr_rag_007_normal(client):
    owner, headers = _tenant(client, "rag007@acme.test")
    document = _ingest(client, headers, "薪酬制度", "薪酬带宽属于机密信息，仅管理员可见。")
    acl = client.put(
        f"/api/knowledge/documents/{document['id']}/acl",
        headers=headers,
        json={"rules": [{"subject_type": "role", "subject": "owner", "permission": "read"}]},
    )
    assert acl.status_code == 200, acl.text
    result = client.post("/api/knowledge/search", headers=headers, json={"query": "薪酬带宽"}).json()
    assert [hit["document_id"] for hit in result["hits"]] == [document["id"]]
    assert result["acl_denied"] == []
    assert "doc.acl.update" in _audit_actions(client, headers, "doc.acl.update")


def test_fr_rag_007_invalid(client):
    owner, headers = _tenant(client, "rag007b@acme.test", "ACL 租户")
    document = _ingest(client, headers, "机密文档", "只有管理员能看这份机密文档。")
    client.put(
        f"/api/knowledge/documents/{document['id']}/acl",
        headers=headers,
        json={"rules": [{"subject_type": "role", "subject": "admin", "permission": "read"}]},
    )
    member_headers = _member(client, headers, "member007@acme.test")
    result = client.post("/api/knowledge/search", headers=member_headers, json={"query": "机密文档"}).json()
    assert result["hits"] == []
    assert document["id"] in result["acl_denied"]
    assert "rag.acl.denied" in _audit_actions(client, headers, "rag.acl.denied")


# ---------------------------------------------------------------- FR-RAG-008
def test_fr_rag_008_normal(client):
    owner, headers = _tenant(client, "rag008@acme.test")
    document = _ingest(client, headers, "采购制度", "采购超过五万元需要三家比价。")
    client.put(
        f"/api/knowledge/documents/{document['id']}/tags", headers=headers, json={"tags": ["采购", "比价"]}
    )
    result = client.post(
        "/api/knowledge/search/rerank", headers=headers, json={"query": "采购比价", "top_k": 3}
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["mode"] == "rule+similarity"
    assert body["hits"] and body["hits"][0]["rank"] == 1
    assert body["hits"][0]["final_score"] >= body["hits"][-1]["final_score"]
    assert 0 <= body["hits"][0]["rule_score"] <= 1


def test_fr_rag_008_invalid(client):
    owner, headers = _tenant(client, "rag008b@acme.test")
    empty = client.post("/api/knowledge/search/rerank", headers=headers, json={"query": ""})
    assert empty.status_code == 422, empty.text
    missing_strategy = client.post(
        "/api/knowledge/search/rerank", headers=headers, json={"query": "x", "strategy_id": "rts_missing"}
    )
    assert missing_strategy.status_code == 404, missing_strategy.text


# ---------------------------------------------------------------- FR-RAG-009
def test_fr_rag_009_normal(client):
    owner, headers = _tenant(client, "rag009@acme.test")
    _ingest(client, headers, "合同模板", "合同签署前需要法务复核，并保留审批记录。")
    _ingest(client, headers, "用印流程", "用印需要部门负责人和法务双签。")
    result = client.post(
        "/api/knowledge/context", headers=headers, json={"query": "合同签署与用印", "token_budget": 400}
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["text"].startswith("[1]")
    assert body["used_tokens"] <= 400
    assert body["bundle_id"].startswith("ctx")
    assert "rag.context.assemble" in _audit_actions(client, headers, "rag.context.assemble")


def test_fr_rag_009_invalid(client):
    owner, headers = _tenant(client, "rag009b@acme.test")
    empty = client.post("/api/knowledge/context", headers=headers, json={"query": ""})
    assert empty.status_code == 422, empty.text
    # 预算越界时夹紧而不是报错，避免调用方因参数抖动失败
    _ingest(client, headers, "预算文档", "预算相关的内容。")
    clamped = client.post(
        "/api/knowledge/context", headers=headers, json={"query": "预算", "token_budget": 999999}
    ).json()
    assert clamped["token_budget"] == 8000


# ---------------------------------------------------------------- FR-RAG-010
def test_fr_rag_010_normal(client):
    owner, headers = _tenant(client, "rag010@acme.test")
    document = _ingest(client, headers, "可定位文档", "第一段：总则。\n\n第二段：适用范围包括所有部门。")
    hits = client.post("/api/knowledge/search", headers=headers, json={"query": "适用范围"}).json()["hits"]
    chunk_id = hits[0]["chunk_id"]
    result = client.get(
        f"/api/knowledge/documents/{document['id']}/locate",
        headers=headers,
        params={"chunk_id": chunk_id, "message_id": "msg_test"},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert chunk_id in body["deep_link"] and document["id"] in body["deep_link"]
    assert body["chunk"]["id"] == chunk_id
    assert body["context"]
    assert "rag.citation.open" in _audit_actions(client, headers, "rag.citation.open")


def test_fr_rag_010_invalid(client):
    owner, headers = _tenant(client, "rag010b@acme.test")
    missing = client.get("/api/knowledge/documents/doc_missing/locate", headers=headers)
    assert missing.status_code == 404, missing.text
    document = _ingest(client, headers, "空分块文档", "内容")
    other = client.get(
        "/api/knowledge/documents/doc_missing/locate", headers=headers, params={"chunk_id": "chk_x"}
    )
    assert other.status_code == 404


# ---------------------------------------------------------------- FR-RAG-011
def test_fr_rag_011_normal(client):
    owner, headers = _tenant(client, "rag011@acme.test")
    _ingest(client, headers, "无关文档", "这里讲的是食堂菜单和停车位安排。")
    strict = _strategy(client, headers, "严格阈值", min_score=0.99, refusal_enabled=True)
    result = client.post(
        "/api/knowledge/answer",
        headers=headers,
        json={"query": "海外并购的税务处理", "strategy_id": strict["id"]},
    ).json()
    assert result["grounded"] is False
    assert result["decision"]["outcome"] == "refuse"
    assert result["answer"] and "没有足够依据" in result["answer"]
    assert "rag.refusal" in _audit_actions(client, headers, "rag.refusal")


def test_fr_rag_011_invalid(client):
    owner, headers = _tenant(client, "rag011b@acme.test")
    result = client.post("/api/knowledge/search", headers=headers, json={"query": "任何问题"}).json()
    assert result["channel"] == "empty"
    assert result["hits"] == []
    assert result["decision"]["outcome"] == "refuse"
    assert result["reason"]


def test_refusal_uses_absolute_coverage_not_query_relative_score(client):
    """拒答要拦得住「库外问题」，光看融合分拦不住。

    融合分按「本次查询的最高分」归一化，任何问题的头名都接近 1.0，
    用 min_score 判拒答等于没有阈值。覆盖率是绝对量：问的事库里没有，就该拒。
    """

    owner, headers = _tenant(client, "rag011c@acme.test")
    _ingest(client, headers, "付款管理办法", "第二条 标准付款账期为发票签收后 45 个自然日。")
    strategy = _strategy(client, headers, "覆盖率拒答", min_score=0.1, min_coverage=0.34,
                         refusal_enabled=True)

    related = client.post(
        "/api/knowledge/search", headers=headers,
        json={"query": "标准付款账期是多少天", "strategy_id": strategy["id"]},
    ).json()
    assert related["decision"]["outcome"] == "answer", related["decision"]
    assert related["decision"]["coverage"] >= 0.34

    unrelated = client.post(
        "/api/knowledge/search", headers=headers,
        json={"query": "火星殖民地的企业所得税税率是多少", "strategy_id": strategy["id"]},
    ).json()
    assert unrelated["decision"]["outcome"] == "refuse", unrelated["decision"]
    # 有命中但相关度是「查询内归一化」的情形下，拒答只能靠覆盖率兜住；
    # 没有命中时直接按「没命中」拒。两种路径都必须拒。
    if unrelated["hits"]:
        assert unrelated["decision"]["coverage"] < 0.34


def test_semantic_evidence_is_joint_and_requires_verification_in_borderline():
    """真实 120 题测出的边界：三条换说法正例不能被阈值提前拒掉，也不能把余弦当结论。"""

    # 采购定标后多久要签完合同？/ 账号可以多人共用吗？/ 产假有多少天？
    for similarity, coverage in ((0.5309, 0.1105), (0.4876, 0.2275), (0.5172, 0.2097)):
        allowed, verify = rag_service._semantic_evidence(similarity, coverage, 0.25)
        assert allowed is True
        assert verify is True
    # 库外题「海外分公司的用印流程由谁审批？」余弦更高，仍只能放行给模型核验，不能直接当依据。
    assert rag_service._semantic_evidence(0.6171, 0.1596, 0.25) == (True, True)
    # 低语义、低覆盖仍由前置拒答直接拦下。
    assert rag_service._semantic_evidence(0.40, 0.10, 0.25) == (False, False)


# ---------------------------------------------------------------- FR-RAG-012
def test_fr_rag_012_normal(client):
    owner, headers = _tenant(client, "rag012@acme.test")
    base = _base(client, headers, "图谱库")
    document = _ingest(client, headers, "供应商管理办法", "供应商准入需要资质审查。")
    client.post(f"/api/knowledge/bases/{base['id']}/documents/{document['id']}", headers=headers)
    client.put(
        f"/api/knowledge/documents/{document['id']}/tags",
        headers=headers,
        json={"tags": ["供应商", "资质"]},
    )
    extracted = client.post(
        "/api/knowledge/graph/extract", headers=headers, params={"base_id": base["id"]}
    ).json()
    assert extracted["entities"] >= 3 and extracted["relations"] >= 2
    graph = client.get("/api/knowledge/graph", headers=headers).json()
    assert graph["nodes"] and graph["edges"]
    assert "kg.entity.upsert" in _audit_actions(client, headers, "kg.entity.upsert")


def test_fr_rag_012_invalid(client):
    owner, headers = _tenant(client, "rag012b@acme.test")
    entity = client.post("/api/knowledge/graph/entities", headers=headers, json={"name": "实体甲"}).json()
    self_loop = client.post(
        "/api/knowledge/graph/relations",
        headers=headers,
        json={"from_id": entity["id"], "to_id": entity["id"]},
    )
    assert self_loop.status_code == 422, self_loop.text
    missing = client.post(
        "/api/knowledge/graph/relations",
        headers=headers,
        json={"from_id": entity["id"], "to_id": "kge_missing"},
    )
    assert missing.status_code == 404, missing.text


# ---------------------------------------------------------------- FR-RAG-013
def test_fr_rag_013_normal(client):
    owner, headers = _tenant(client, "rag013@acme.test")
    for index in range(6):
        _ingest(client, headers, f"制度{index}", f"第 {index} 条制度内容，编号 {index}，涉及流程与审批要求。")
    created = client.post(
        "/api/knowledge/eval", headers=headers, json={"name": "合成评测集", "count": 100, "negatives": 20}
    )
    assert created.status_code == 200, created.text
    eval_set = created.json()
    assert eval_set["question_count"] >= 100
    assert eval_set["source"] == "synthetic"
    run = client.post(f"/api/knowledge/eval/{eval_set['id']}/run", headers=headers, json={})
    assert run.status_code == 200, run.text
    body = run.json()
    assert 0 <= body["recall5"] <= 1
    assert 0 <= body["citation_precision"] <= 1
    assert 0 <= body["refusal_accuracy"] <= 1
    assert body["positives"] >= 100
    assert "rag.eval.run" in _audit_actions(client, headers, "rag.eval.run")


def test_fr_rag_013_invalid(client):
    owner, headers = _tenant(client, "rag013b@acme.test")
    empty = client.post("/api/knowledge/eval", headers=headers, json={"name": "空集", "count": 100})
    assert empty.status_code == 422, empty.text
    missing_run = client.post("/api/knowledge/eval/evs_missing/run", headers=headers, json={})
    assert missing_run.status_code == 404, missing_run.text


# ---------------------------------------------------------------- FR-RAG-014
def test_fr_rag_014_normal(client):
    owner, headers = _tenant(client, "rag014@acme.test")
    _ingest(client, headers, "灰度文档", "灰度发布需要观察指标后全量。")
    strategy = _strategy(client, headers, "灰度策略", min_score=0.1)
    patched = client.patch(
        f"/api/knowledge/search/strategies/{strategy['id']}", headers=headers, json={"top_k": 8}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["active_version"] == 2
    rolled = client.post(
        f"/api/knowledge/search/strategies/{strategy['id']}/rollout",
        headers=headers,
        json={"version": 2, "percent": 100},
    )
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["applied"] is True
    assert "rag.strategy.rollout" in _audit_actions(client, headers, "rag.strategy.rollout")
    assert "rag.strategy.update" in _audit_actions(client, headers, "rag.strategy.update")


def test_fr_rag_014_invalid(client):
    owner, headers = _tenant(client, "rag014b@acme.test")
    strategy = _strategy(client, headers, "灰度边界")
    bad_percent = client.post(
        f"/api/knowledge/search/strategies/{strategy['id']}/rollout",
        headers=headers,
        json={"version": 1, "percent": 150},
    )
    assert bad_percent.status_code == 422, bad_percent.text
    bad_version = client.post(
        f"/api/knowledge/search/strategies/{strategy['id']}/rollout",
        headers=headers,
        json={"version": 99, "percent": 50},
    )
    assert bad_version.status_code == 404, bad_version.text
