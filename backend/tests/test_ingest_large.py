"""大文档入库的两条防线（DEF-07 复测暴露的下一层问题）。

现象：8MB 文本上传在 PostgreSQL 上返回 500，日志是
`IdleInTransactionSessionTimeout: terminating connection`。

根因有两条：
  1. 解析 + 嵌入跑在权限校验开启的事务里，60 秒不发语句就被 PG 掐断；
  2. 5000+ 个分块一次性塞进一个 /embeddings 请求，上游必拒，然后
     在 llm_timeout（120 秒）上慢慢超时，正好把事务拖死。

两条都从行为断言：嵌入调用时不允许持有事务；嵌入请求必须分批。
"""

from __future__ import annotations

from sqlalchemy import text

from app.core import db
from app.core.tenant_context import TenantContext, bound
from app.services import embeddings, indexing, knowledge
from tests.conftest import auth_headers, register_tenant


class _FakeResponse:
    def __init__(self, count: int, dim: int = 4) -> None:
        self.status_code = 200
        self._count = count
        self._dim = dim

    def json(self) -> dict:
        return {"data": [{"index": i, "embedding": [0.1] * self._dim} for i in range(self._count)]}


class _FakeClient:
    """记录每次请求送了多少条输入，不真的出网。"""

    calls: list[int] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def post(self, url, json=None, headers=None):  # noqa: A002 - 与 httpx 签名一致
        batch = list(json.get("input") or [])
        _FakeClient.calls.append(len(batch))
        return _FakeResponse(len(batch))


def test_embed_splits_large_input_into_batches(monkeypatch):
    monkeypatch.setattr(embeddings, "embedding_ready", lambda: True)
    monkeypatch.setattr(embeddings.httpx, "Client", _FakeClient)
    _FakeClient.calls = []

    texts = [f"第 {i} 段" for i in range(200)]
    result = embeddings.embed(texts)

    assert result.channel == "semantic"
    assert len(result.vectors or []) == 200
    # 上游硬上限：text-embedding-v4 超过 10 条直接 400
    assert max(_FakeClient.calls) <= embeddings._batch_size() <= 10
    assert sum(_FakeClient.calls) == 200
    assert len(_FakeClient.calls) == 20  # 200 / 10


def test_embed_reports_upstream_reason_instead_of_bare_class_name(monkeypatch):
    """回落必须说清原因：只留 RuntimeError 等于没法排查。"""

    class _BadClient(_FakeClient):
        def post(self, url, json=None, headers=None):  # noqa: A002
            response = _FakeResponse(0)
            response.status_code = 400
            response.text = '{"error":{"message":"batch size is invalid"}}'
            return response

    monkeypatch.setattr(embeddings, "embedding_ready", lambda: True)
    monkeypatch.setattr(embeddings.httpx, "Client", _BadClient)

    result = embeddings.embed(["a", "b"])

    assert result.channel == "keyword"
    assert "400" in result.reason and "batch size is invalid" in result.reason


def test_ingest_does_not_hold_transaction_during_embedding(client, monkeypatch):
    """嵌入是外网调用，绝不能发生在未提交的事务里。"""

    owner = register_tenant(client, email="bigdoc@acme.test", tenant_name="BigDoc")
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]
    seen: dict[str, bool] = {}

    def fake_embed(texts, **kwargs):
        # 关键断言：调用外网时这条 session 上不应有打开的事务
        seen["in_transaction"] = session.in_transaction()
        return embeddings.EmbeddingResult(vectors=None, channel="keyword", reason="测试")

    monkeypatch.setattr(embeddings, "embed", fake_embed)

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            document = knowledge.ingest_file(
                session,
                filename="big.txt",
                data=("供应商结算管理办法：预付款比例不超过合同总额的 30%。\n" * 400).encode("utf-8"),
                title="大文档",
            )
            session.commit()
            assert document.chunk_count > 0

    assert seen.get("in_transaction") is False


def test_large_document_returns_202_and_defers_embedding(client, monkeypatch):
    """超阈值文档：请求里不嵌入，先返回 202 + indexing，交给后台。"""

    owner = register_tenant(client, email="async@acme.test", tenant_name="Async")
    submitted: dict[str, str] = {}
    monkeypatch.setattr(indexing, "submit", lambda did, tid, uid: submitted.update(doc=did, tenant=tid))

    def explode(texts):
        raise AssertionError("大文档不允许在请求里做嵌入")

    monkeypatch.setattr(embeddings, "embed", explode)

    # 每块 700 字、重叠 120，20 万字约 340 块，远超默认阈值 120
    content = ("供应商结算管理办法：预付款比例不超过合同总额的 30%。\n" * 6000).encode("utf-8")
    response = client.post(
        "/api/knowledge/documents",
        headers=auth_headers(owner),
        files={"file": ("big.txt", content, "text/plain")},
        data={"title": "大文档"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "indexing"
    assert body["chunk_count"] > 120
    assert submitted["doc"] == body["id"]


def test_background_index_fills_vectors_and_finishes(client, monkeypatch):
    """后台任务把 indexing 推到 ready，并且真的写了向量。"""

    owner = register_tenant(client, email="bg@acme.test", tenant_name="BG")
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]
    seen: dict[str, bool] = {}

    def fake_embed(texts, **kwargs):
        # 与同步入库同一条约束：嵌入期间不允许持有事务
        seen["in_transaction"] = session.in_transaction()
        return embeddings.EmbeddingResult(vectors=[[0.1] * 8 for _ in texts], channel="semantic")

    monkeypatch.setattr(embeddings, "embed", fake_embed)
    monkeypatch.setattr(indexing, "submit", lambda *args: None)

    content = ("供应商结算管理办法：预付款比例不超过合同总额的 30%。\n" * 6000).encode("utf-8")
    response = client.post(
        "/api/knowledge/documents",
        headers=auth_headers(owner),
        files={"file": ("bg.txt", content, "text/plain")},
        data={"title": "后台索引"},
    )
    assert response.status_code == 202
    document_id = response.json()["id"]

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            state = indexing.index_document(session, document_id)
            assert state == "ready"
            session.commit()
            document = session.get(knowledge.Document, document_id)
            assert document.embedding_channel == "semantic"
            chunks = list(session.scalars(
                __import__("sqlalchemy").select(knowledge.Chunk).where(knowledge.Chunk.document_id == document_id)
            ).all())
            assert chunks and all(chunk.embedding for chunk in chunks)

    assert seen.get("in_transaction") is False


def test_embed_partial_failure_keeps_successful_batches(monkeypatch):
    """一次瞬时 500 不该让已经算好的批次白算。"""

    monkeypatch.setattr(embeddings, "embedding_ready", lambda: True)
    monkeypatch.setattr(embeddings.httpx, "Client", _FakeClient)

    real = embeddings._embed_batch

    def flaky(client, settings, batch, index):
        if index == 1:  # 第二批必挂
            raise RuntimeError("HTTP 500（第 2 批）")
        return real(client, settings, batch, index)

    monkeypatch.setattr(embeddings, "_embed_batch", flaky)
    monkeypatch.setattr(embeddings.time, "sleep", lambda *_: None)

    texts = [f"第 {i} 段" for i in range(30)]
    result = embeddings.embed(texts, tolerate_partial=True)

    assert result.channel == "semantic"
    assert len(result.vectors or []) == len(texts)
    assert result.failed == 10
    assert sum(1 for vector in result.vectors or [] if vector is None) == 10
    # 与输入一一对应：第 10–19 条为空，其余有值
    assert all(result.vectors[i] is not None for i in list(range(10)) + list(range(20, 30)))
    assert "第 2 批" in result.reason


def test_embed_partial_failure_all_failed_falls_back_to_keyword(monkeypatch):
    """全挂时仍然明确回落关键词，不假装语义。"""

    monkeypatch.setattr(embeddings, "embedding_ready", lambda: True)
    monkeypatch.setattr(embeddings.httpx, "Client", _FakeClient)

    def always_fail(client, settings, batch, index):
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(embeddings, "_embed_batch", always_fail)
    monkeypatch.setattr(embeddings.time, "sleep", lambda *_: None)

    result = embeddings.embed(["a", "b"], tolerate_partial=True)

    assert result.channel == "keyword"
    assert result.vectors is None
    assert "503" in result.reason


def test_background_index_skips_chunks_that_already_have_vectors(client, monkeypatch):
    """续跑只补缺的块，不从第一块重算。"""

    owner = register_tenant(client, email="resume@acme.test", tenant_name="Resume")
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    content = ("供应商结算管理办法：预付款比例不超过合同总额的 30%。\n" * 6000).encode("utf-8")
    monkeypatch.setattr(indexing, "submit", lambda *args: None)
    response = client.post(
        "/api/knowledge/documents",
        headers=auth_headers(owner),
        files={"file": ("resume.txt", content, "text/plain")},
        data={"title": "续跑"},
    )
    assert response.status_code == 202
    document_id = response.json()["id"]

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            from sqlalchemy import select

            chunk_ids = [row[0] for row in session.execute(
                select(knowledge.Chunk.id).where(knowledge.Chunk.document_id == document_id)
            ).all()]
    assert len(chunk_ids) > 10
    already = set(chunk_ids[: len(chunk_ids) // 2])

    def fake_existing(session, ids):
        # 模拟真实实现会发一条 SELECT：续跑查询不能把事务留到嵌入期间。
        session.execute(text("SELECT 1"))
        return already & set(ids)

    monkeypatch.setattr(indexing.vector_store, "existing_chunk_ids", fake_existing)

    seen: dict[str, int] = {}
    seen_transaction: dict[str, bool] = {}

    def fake_embed(texts, **kwargs):
        seen_transaction["in_transaction"] = session.in_transaction()
        seen["calls"] = seen.get("calls", 0) + 1
        seen["texts"] = seen.get("texts", 0) + len(texts)
        return embeddings.EmbeddingResult(vectors=[[0.1] * 8 for _ in texts], channel="semantic")

    monkeypatch.setattr(embeddings, "embed", fake_embed)

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            assert indexing.index_document(session, document_id) == "ready"
            session.commit()
            document = session.get(knowledge.Document, document_id)
            assert document.embedding_channel == "semantic"
            assert document.error == ""
            assert knowledge.document_row(document)["needs_index"] is False

    # 只把没有向量的那一半送进嵌入
    assert seen["texts"] == len(chunk_ids) - len(already)
    # 续跑前查过 chunk_vectors，但嵌入期间必须没有打开的事务
    assert seen_transaction["in_transaction"] is False


def test_background_index_partial_result_is_labelled_honestly(client, monkeypatch):
    """部分块没算上时，通道记语义但必须写明缺多少。"""

    owner = register_tenant(client, email="partial@acme.test", tenant_name="Partial")
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    content = ("供应商结算管理办法：预付款比例不超过合同总额的 30%。\n" * 6000).encode("utf-8")
    monkeypatch.setattr(indexing, "submit", lambda *args: None)
    response = client.post(
        "/api/knowledge/documents",
        headers=auth_headers(owner),
        files={"file": ("partial.txt", content, "text/plain")},
        data={"title": "部分完成"},
    )
    assert response.status_code == 202
    document_id = response.json()["id"]

    state = {"calls": 0}

    def half_embed(texts, **kwargs):
        # 只有第一段窗口掉 5 块，其余正常
        state["calls"] += 1
        vectors: list[list[float] | None] = [[0.1] * 8 for _ in texts]
        if state["calls"] == 1:
            for position in range(0, min(5, len(texts))):
                vectors[position] = None
            return embeddings.EmbeddingResult(
                vectors=vectors, channel="semantic", reason="第 1 批：RuntimeError: HTTP 500", failed=5
            )
        return embeddings.EmbeddingResult(vectors=vectors, channel="semantic")

    monkeypatch.setattr(embeddings, "embed", half_embed)

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            assert indexing.index_document(session, document_id) == "ready"
            session.commit()
            document = session.get(knowledge.Document, document_id)
            assert document.embedding_channel == "semantic"
            assert "索引未完成" in document.error
            assert "索引未完成：5/" in document.error and "只参与关键词匹配" in document.error
            assert knowledge.document_row(document)["needs_index"] is True


def test_background_index_unexpected_failure_does_not_stay_indexing(client, monkeypatch):
    """后台线程遇到意外异常时，文档不能永久停在 indexing。"""

    owner = register_tenant(client, email="boom@acme.test", tenant_name="Boom")
    tenant_id = owner["tenant"]["id"]
    user_id = owner["user"]["id"]

    content = ("供应商结算管理办法：预付款比例不超过合同总额的 30%。\n" * 6000).encode("utf-8")
    monkeypatch.setattr(indexing, "submit", lambda *args: None)
    response = client.post(
        "/api/knowledge/documents",
        headers=auth_headers(owner),
        files={"file": ("boom.txt", content, "text/plain")},
        data={"title": "后台异常"},
    )
    assert response.status_code == 202
    document_id = response.json()["id"]

    def boom(_session, _document_id):
        raise RuntimeError("模拟后台索引意外异常")

    monkeypatch.setattr(indexing, "index_document", boom)
    indexing._run(document_id, tenant_id, user_id)

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, user_id=user_id, role="owner")):
            document = session.get(knowledge.Document, document_id)
            assert document.status == "ready"
            assert document.embedding_channel == "keyword"
            assert "后台索引异常" in document.error
            assert "可重试补齐索引" in document.error
