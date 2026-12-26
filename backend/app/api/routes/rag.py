"""RAG 能力域路由：知识库分区、切分策略、标签、嵌入模型、索引任务、检索策略与灰度、
重排、上下文组装、拒答回答、引用定位、文档 ACL、知识图谱与评测。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import Principal, current_principal, db_session
from app.services import eval_suite
from app.services import rag as rag_service

router = APIRouter()


class BaseIn(BaseModel):
    name: str
    department: str = ""
    classification: str = "internal"
    description: str = ""
    slug: str = ""


class ChunkStrategyIn(BaseModel):
    max_chars: int = 700
    overlap: int = 120
    min_chunk: int = 40
    splitter: str = "paragraph"
    name: str = ""


class TagsIn(BaseModel):
    tags: list[str] = Field(default_factory=list)
    source: str = "manual"


class EmbeddingModelIn(BaseModel):
    name: str
    provider: str = "platform"
    dimension: int = 0
    batch_size: int = 16
    normalize: bool = True
    version: str = "v1"
    is_default: bool = False


class StrategyIn(BaseModel):
    name: str
    keyword_weight: float = 0.5
    vector_weight: float = 0.5
    top_k: int = 5
    min_score: float = 0.35
    min_coverage: float = 0.25
    rerank_enabled: bool = True
    refusal_enabled: bool = True


class StrategyPatch(BaseModel):
    keyword_weight: float | None = None
    vector_weight: float | None = None
    top_k: int | None = None
    min_score: float | None = None
    min_coverage: float | None = None
    rerank_enabled: bool | None = None
    refusal_enabled: bool | None = None


class RolloutIn(BaseModel):
    version: int
    percent: int


class RerankIn(BaseModel):
    query: str
    top_k: int = 5
    strategy_id: str = ""
    # 留空用服务端配置；rules / model / auto 可用来做同一查询的 A/B
    mode: str = ""


class ContextIn(BaseModel):
    query: str
    top_k: int = 5
    token_budget: int = 1200
    session_id: str = ""
    strategy_id: str = ""


class AnswerIn(BaseModel):
    query: str
    top_k: int = 5
    session_id: str = ""
    strategy_id: str = ""


class AclIn(BaseModel):
    rules: list[dict] = Field(default_factory=list)


class EntityIn(BaseModel):
    name: str
    type: str = "concept"
    props: dict = Field(default_factory=dict)
    document_id: str = ""


class RelationIn(BaseModel):
    from_id: str
    to_id: str
    relation: str = "co_occurs"
    weight: float = 1.0


class EvalIn(BaseModel):
    name: str
    count: int = 100
    negatives: int = 20
    base_id: str = ""


class EvalRunIn(BaseModel):
    strategy_id: str = ""


class EvalImportIn(BaseModel):
    """导入金标准集：题目由业务方标注，标准答案与「必须出现的事实」逐条给出。"""

    name: str
    corpus_note: str = ""
    items: list[dict] = Field(default_factory=list)


class EvalBenchmarkIn(BaseModel):
    strategy_id: str = ""
    # with_answer=True 走完整链路（检索 → 生成 → 事实覆盖）；False 只算召回与拒答。
    with_answer: bool = True
    top_k: int = 5
    # 调试用：只跑前 N 题，0 表示全跑
    limit: int = 0


# ------------------------------------------------------------ 知识库分区
@router.get("/knowledge/bases")
def list_bases(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return rag_service.list_bases(session)


@router.post("/knowledge/bases")
def create_base(
    payload: BaseIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.create_base(
        session,
        name=payload.name,
        department=payload.department,
        classification=payload.classification,
        description=payload.description,
        slug=payload.slug,
    )
    session.commit()
    return rag_service.base_row(session, row)


@router.get("/knowledge/bases/{base_id}")
def get_base(
    base_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return rag_service.base_row(session, rag_service.get_base(session, base_id))


@router.post("/knowledge/bases/{base_id}/documents/{document_id}")
def attach_document(
    base_id: str,
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    rag_service.attach_document(session, document_id, base_id)
    session.commit()
    return {"base_id": base_id, "document_id": document_id, "attached": True}


# ------------------------------------------------------------ 切分策略
@router.get("/knowledge/bases/{base_id}/chunk-strategy")
def get_chunk_strategy(
    base_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return rag_service.get_chunk_strategy(session, base_id)


@router.put("/knowledge/bases/{base_id}/chunk-strategy")
def set_chunk_strategy(
    base_id: str,
    payload: ChunkStrategyIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.set_chunk_strategy(
        session,
        base_id,
        max_chars=payload.max_chars,
        overlap=payload.overlap,
        min_chunk=payload.min_chunk,
        splitter=payload.splitter,
        name=payload.name,
    )
    session.commit()
    return rag_service.strategy_row(row)


# ------------------------------------------------------------ 标签
@router.get("/knowledge/documents/{document_id}/tags")
def list_tags(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return rag_service.list_tags(session, document_id)


@router.put("/knowledge/documents/{document_id}/tags")
def put_tags(
    document_id: str,
    payload: TagsIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    rows = rag_service.add_tags(session, document_id, payload.tags, source=payload.source)
    session.commit()
    return rows


# ------------------------------------------------------------ 嵌入模型
@router.get("/knowledge/embedding-models")
def list_embedding_models(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return rag_service.list_embedding_models(session)


@router.post("/knowledge/embedding-models")
def upsert_embedding_model(
    payload: EmbeddingModelIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.upsert_embedding_model(
        session,
        name=payload.name,
        provider=payload.provider,
        dimension=payload.dimension,
        batch_size=payload.batch_size,
        normalize=payload.normalize,
        version=payload.version,
        is_default=payload.is_default,
    )
    session.commit()
    return rag_service.embedding_model_row(row)


# ------------------------------------------------------------ 索引任务
@router.post("/knowledge/bases/{base_id}/reindex")
def reindex_base(
    base_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    job = rag_service.reindex(session, base_id=base_id, kind="base")
    session.commit()
    return rag_service.index_job_row(job)


@router.post("/knowledge/documents/{document_id}/reindex")
def reindex_document(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    job = rag_service.reindex(session, document_id=document_id, kind="document")
    session.commit()
    return rag_service.index_job_row(job)


@router.get("/knowledge/index-jobs/{job_id}")
def get_index_job(
    job_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return rag_service.get_index_job(session, job_id)


# ------------------------------------------------------------ 检索策略
@router.get("/knowledge/search/strategies")
def list_strategies(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return rag_service.list_strategies(session)


@router.post("/knowledge/search/strategies")
def create_strategy(
    payload: StrategyIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.create_strategy(
        session,
        name=payload.name,
        keyword_weight=payload.keyword_weight,
        vector_weight=payload.vector_weight,
        top_k=payload.top_k,
        min_score=payload.min_score,
        min_coverage=payload.min_coverage,
        rerank_enabled=payload.rerank_enabled,
        refusal_enabled=payload.refusal_enabled,
    )
    session.commit()
    return rag_service.strategy_public(row)


@router.patch("/knowledge/search/strategies/{strategy_id}")
def update_strategy(
    strategy_id: str,
    payload: StrategyPatch,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.update_strategy(
        session,
        strategy_id,
        keyword_weight=payload.keyword_weight,
        vector_weight=payload.vector_weight,
        top_k=payload.top_k,
        min_score=payload.min_score,
        min_coverage=payload.min_coverage,
        rerank_enabled=payload.rerank_enabled,
        refusal_enabled=payload.refusal_enabled,
    )
    session.commit()
    return rag_service.strategy_public(row)


@router.post("/knowledge/search/strategies/{strategy_id}/rollout")
def rollout(
    strategy_id: str,
    payload: RolloutIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.rollout(session, strategy_id, version=payload.version, percent=payload.percent)
    session.commit()
    return result


# ------------------------------------------------------------ 重排 / 上下文 / 回答
@router.post("/knowledge/search/rerank")
def rerank(
    payload: RerankIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.rerank_preview(
        session,
        payload.query,
        top_k=payload.top_k,
        strategy_id=payload.strategy_id or None,
        mode=payload.mode,
    )
    session.commit()
    return result


@router.post("/knowledge/context")
def build_context(
    payload: ContextIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.search(
        session, payload.query, top_k=payload.top_k, strategy_id=payload.strategy_id or None,
        session_id=payload.session_id,
    )
    bundle = rag_service.assemble_context(
        session, result["hits"], token_budget=payload.token_budget, session_id=payload.session_id
    )
    session.commit()
    return {**bundle, "decision": result["decision"], "channel": result["channel"]}


@router.post("/knowledge/answer")
def answer(
    payload: AnswerIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.answer(
        session,
        payload.query,
        top_k=payload.top_k,
        strategy_id=payload.strategy_id or None,
        session_id=payload.session_id,
    )
    session.commit()
    return result


# ------------------------------------------------------------ 引用定位
@router.get("/knowledge/documents/{document_id}/locate")
def locate(
    document_id: str,
    chunk_id: str = Query(default=""),
    message_id: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.locate(session, document_id, chunk_id=chunk_id, message_id=message_id)
    session.commit()
    return result


# ------------------------------------------------------------ 文档 ACL
@router.get("/knowledge/documents/{document_id}/acl")
def get_document_acl(
    document_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return rag_service.list_document_acl(session, document_id)


@router.put("/knowledge/documents/{document_id}/acl")
def put_document_acl(
    document_id: str,
    payload: AclIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    rows = rag_service.set_document_acl(session, document_id, payload.rules)
    session.commit()
    return rows


# ------------------------------------------------------------ 知识图谱
@router.get("/knowledge/graph")
def get_graph(
    entity_id: str = Query(default=""),
    limit: int = Query(default=200),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    return rag_service.graph(session, entity_id=entity_id, limit=limit)


@router.post("/knowledge/graph/entities")
def create_entity(
    payload: EntityIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.upsert_entity(
        session, name=payload.name, type=payload.type, props=payload.props, document_id=payload.document_id
    )
    session.commit()
    return {"id": row.id, "name": row.name, "type": row.type}


@router.post("/knowledge/graph/relations")
def create_relation(
    payload: RelationIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.upsert_relation(
        session, from_id=payload.from_id, to_id=payload.to_id, relation=payload.relation, weight=payload.weight
    )
    session.commit()
    return {"id": row.id, "from": row.from_id, "to": row.to_id, "relation": row.relation}


@router.post("/knowledge/graph/extract")
def extract_graph(
    base_id: str = Query(default=""),
    limit_docs: int = Query(default=50),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.extract_graph(session, base_id=base_id, limit_docs=limit_docs)
    session.commit()
    return result


# ------------------------------------------------------------ 评测
@router.get("/knowledge/eval")
def list_eval_sets(
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return rag_service.list_eval_sets(session)


@router.post("/knowledge/eval")
def create_eval_set(
    payload: EvalIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    row = rag_service.create_eval_set(
        session, name=payload.name, count=payload.count, negatives=payload.negatives, base_id=payload.base_id
    )
    session.commit()
    return rag_service.eval_set_row(row)


@router.post("/knowledge/eval/{set_id}/run")
def run_eval(
    set_id: str,
    payload: EvalRunIn | None = None,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    result = rag_service.run_eval(session, set_id, strategy_id=(payload.strategy_id if payload else "") or None)
    session.commit()
    return result


@router.get("/knowledge/eval/runs")
def list_eval_runs(
    set_id: str = Query(default=""),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> list[dict]:
    return eval_suite.list_runs(session, set_id)


@router.get("/knowledge/eval/runs/{run_id}")
def get_eval_run(
    run_id: str,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """取回一次运行的结果：整集跑分耗时长，客户端超时后靠它取回已落库的结果。"""

    return eval_suite.get_run(session, run_id)


@router.post("/knowledge/eval/import")
def import_eval_set(
    payload: EvalImportIn,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """以 JSON 导入金标准集。

    每题的参考文档必须是租户内已入库的文档（标题、文件名或 document_id）；
    任何一条解析不到都会整批拒绝，避免「导入一半」让指标失真。
    """

    result = eval_suite.import_eval_set(
        session,
        name=payload.name,
        raw_items=payload.items,
        corpus_note=payload.corpus_note,
    )
    session.commit()
    return result


@router.post("/knowledge/eval/import-file")
async def import_eval_file(
    name: str = Form(...),
    corpus_note: str = Form(default=""),
    file: UploadFile = File(...),
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """以文件导入：支持 JSON 数组、JSONL，或表头为 question,answer,facts,document,kind 的 CSV。"""

    raw = await file.read()
    if not raw:
        from app.core.errors import ValidationError

        raise ValidationError("文件为空")
    text = raw.decode("utf-8-sig", errors="replace")
    items = eval_suite.parse_payload(text)
    result = eval_suite.import_eval_set(
        session,
        name=name,
        raw_items=items,
        corpus_note=corpus_note,
        source="imported",
    )
    session.commit()
    return {**result, "filename": file.filename or ""}


@router.post("/knowledge/eval/{set_id}/benchmark")
def run_benchmark(
    set_id: str,
    payload: EvalBenchmarkIn | None = None,
    session: Session = Depends(db_session),
    principal: Principal = Depends(current_principal),
) -> dict:
    """跑金标准集：检索 → 组装上下文 → 模型作答 → 按事实覆盖打分。"""

    body = payload or EvalBenchmarkIn()
    result = eval_suite.run_benchmark(
        session,
        set_id,
        strategy_id=body.strategy_id or None,
        with_answer=body.with_answer,
        top_k=body.top_k,
        limit=body.limit,
    )
    session.commit()
    return result
