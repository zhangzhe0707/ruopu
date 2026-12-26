"""pgvector 落库与近邻检索（仅 PostgreSQL）。

SQLite 下跳过：那里的检索走进程内余弦，不涉及 `chunk_vectors` 这张表。
这条用例存在的理由：该表曾经「只读不写」，生产语义检索会静默退化成兜底，
而且不报错——只有真库能揭穿。
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core import db
from app.core.config import get_settings
from app.services import embeddings
from tests.conftest import auth_headers, register_tenant, tenant_session


@pytest.fixture()
def pg_client(client):
    if db.dialect_name() != "postgresql":
        pytest.skip("需要 PostgreSQL + pgvector")
    return client


def _unit(index: int, dim: int) -> list[float]:
    vector = [0.0] * dim
    vector[index] = 1.0
    return vector


def _tenant(client, email: str) -> tuple[dict, dict]:
    owner = register_tenant(client, email=email, tenant_name="PG 向量")
    return owner, auth_headers(owner)


def test_ingest_writes_chunk_vectors(pg_client, monkeypatch):
    """入库后 chunk_vectors 必须有行：否则近邻检索永远查空表。"""

    dim = get_settings().embedding_dim
    monkeypatch.setattr(
        embeddings,
        "embed",
        lambda texts: embeddings.EmbeddingResult(
            vectors=[_unit(index % dim, dim) for index in range(len(texts))],
            channel="semantic",
            reason="",
        ),
    )
    owner, headers = _tenant(pg_client, "pgvec1@acme.test")
    created = pg_client.post(
        "/api/knowledge/text",
        headers=headers,
        json={
            "title": "付款办法",
            "content": "标准付款账期为发票签收后 45 个自然日。\n\n预付款不得超过合同总额的 30%。",
            "source_type": "md",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    document_id = body["id"]
    chunk_count = int(body["chunk_count"])
    assert chunk_count >= 1

    with tenant_session(owner["tenant"]["id"]) as session:
        stored = session.execute(
            text("select count(*) from chunk_vectors where tenant_id = :tenant"),
            {"tenant": owner["tenant"]["id"]},
        ).scalar()
        dims = session.execute(
            text("select distinct vector_dims(embedding) from chunk_vectors where tenant_id = :tenant"),
            {"tenant": owner["tenant"]["id"]},
        ).scalars().all()
    assert stored == chunk_count
    assert dims == [dim]

    removed = pg_client.delete(f"/api/knowledge/documents/{document_id}", headers=headers)
    assert removed.status_code in (200, 204), removed.text
    with tenant_session(owner["tenant"]["id"]) as session:
        left = session.execute(
            text("select count(*) from chunk_vectors where tenant_id = :tenant"),
            {"tenant": owner["tenant"]["id"]},
        ).scalar()
    assert left == 0, "删除文档应级联清掉向量行"


def test_search_uses_pgvector_not_fallback(pg_client, monkeypatch):
    """检索必须命中 pgvector 引擎，且租户过滤在 SQL 层就生效。"""

    dim = get_settings().embedding_dim
    monkeypatch.setattr(
        embeddings,
        "embed",
        lambda texts: embeddings.EmbeddingResult(
            vectors=[_unit(0, dim) for _ in texts], channel="semantic", reason=""
        ),
    )
    owner, headers = _tenant(pg_client, "pgvec2@acme.test")
    for index in range(2):
        created = pg_client.post(
            "/api/knowledge/text",
            headers=headers,
            json={
                "title": f"制度 {index}",
                "content": f"第 {index} 条：付款账期为 45 个自然日。",
                "source_type": "md",
            },
        )
        assert created.status_code == 200, created.text

    result = pg_client.post("/api/knowledge/search", headers=headers, json={"query": "付款账期", "top_k": 3})
    assert result.status_code == 200, result.text
    body = result.json()
    # 关键词也有命中时是 hybrid；关键是向量这一路必须走 pgvector，而不是进程内余弦
    assert body["channel"] in {"hybrid", "semantic"}, body
    assert body.get("engine", "").endswith("pgvector"), body
    assert body["hits"], body

    # 另一个租户即便用同一个查询向量，也查不到别人的行（SQL 侧 tenant 过滤）
    _other, other_headers = _tenant(pg_client, "pgvec3@acme.test")
    other = pg_client.post("/api/knowledge/search", headers=other_headers, json={"query": "付款账期", "top_k": 3})
    assert other.status_code == 200, other.text
    assert other.json()["hits"] == []

