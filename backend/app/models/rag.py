"""RAG 能力域模型。

覆盖 FR-RAG-001..014 需要的持久化对象：知识库分区、文档归区、切分策略、标签、
嵌入模型、索引任务、检索策略与版本、重排结果、上下文包、答案决策、引用链接、
文档 ACL 与拒绝记录、知识图谱实体关系、评测集与评测运行。

约定与其他模块一致：主键为 `new_id(prefix)` 生成的字符串，时间列为带时区 UTC，
所有表带 `tenant_id` 且仓储层强制按租户过滤。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin


class KnowledgeBase(Base, IdMixin, TimestampMixin):
    """知识库（逻辑分区）：业务域、部门、密级与来源分区的载体。"""

    __tablename__ = "knowledge_bases"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_kb_tenant_name"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    department: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    classification: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DocumentBase(Base, TimestampMixin):
    """文档与知识库的归属关系（不改 documents 表，避免既有库需 ALTER）。"""

    __tablename__ = "document_bases"

    document_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    base_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)


class ChunkStrategy(Base, IdMixin, TimestampMixin):
    """切分策略：字符预算、重叠、最小片段与切分器类型，可按版本更新。"""

    __tablename__ = "chunk_strategies"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    base_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), default="default", nullable=False)
    max_chars: Mapped[int] = mapped_column(Integer, default=700, nullable=False)
    overlap: Mapped[int] = mapped_column(Integer, default=120, nullable=False)
    min_chunk: Mapped[int] = mapped_column(Integer, default=40, nullable=False)
    splitter: Mapped[str] = mapped_column(String(24), default="paragraph", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class DocTag(Base, IdMixin, TimestampMixin):
    """文档业务标签：部门、密级、业务域等，支持手工与规则批量标注。"""

    __tablename__ = "doc_tags"
    __table_args__ = (UniqueConstraint("tenant_id", "document_id", "tag", name="uq_tag_doc"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    tag: Mapped[str] = mapped_column(String(80), nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class EmbeddingModel(Base, IdMixin, TimestampMixin):
    """向量化模型登记：维度、批大小、归一化与版本，供检索与重建引用。"""

    __tablename__ = "embedding_models"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), default="platform", nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    batch_size: Mapped[int] = mapped_column(Integer, default=16, nullable=False)
    normalize: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[str] = mapped_column(String(40), default="v1", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class IndexJob(Base, IdMixin, TimestampMixin):
    """索引构建/重建任务：全量、按文档或按分区，带进度与失败原因。"""

    __tablename__ = "index_jobs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    base_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="base", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class RetrievalStrategy(Base, IdMixin, TimestampMixin):
    """检索策略：双路权重、召回上限、相关度阈值、重排与拒答开关。"""

    __tablename__ = "retrieval_strategies"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), default="default", nullable=False)
    keyword_weight: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    vector_weight: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    top_k: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    min_score: Mapped[float] = mapped_column(Float, default=0.35, nullable=False)
    # 查询词覆盖率下限：融合分是「本次查询内归一化」的，绝对值才有拒答意义。
    min_coverage: Mapped[float] = mapped_column(Float, default=0.25, nullable=False)
    rerank_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    refusal_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    active_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)


class RetrievalStrategyVersion(Base, IdMixin, TimestampMixin):
    """策略版本：配置快照与灰度比例，用于灰度观察与回滚。"""

    __tablename__ = "retrieval_strategy_versions"
    __table_args__ = (UniqueConstraint("strategy_id", "version", name="uq_strategy_version"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    rollout_percent: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)


class RerankResult(Base, IdMixin, TimestampMixin):
    """重排打分落库：规则分、相似度分、最终分与名次，便于复盘。"""

    __tablename__ = "rerank_results"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    search_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    chunk_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    similarity_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    # 模型重排给的相关度（0-1）；rules 模式下恒为 0，不能与相似度混用
    model_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    final_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rerank_mode: Mapped[str] = mapped_column(String(16), default="rules", nullable=False)


class ContextBundle(Base, IdMixin, TimestampMixin):
    """上下文组装结果：token 预算、实际用量与被选中的分块。"""

    __tablename__ = "context_bundles"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    session_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    token_budget: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)
    used_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_ids: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    strategy: Mapped[str] = mapped_column(String(40), default="dedupe+trim", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class AnswerDecision(Base, IdMixin, TimestampMixin):
    """答案决策：答或拒答、触发原因、最高相关度与阈值。"""

    __tablename__ = "answer_decisions"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    session_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    query: Mapped[str] = mapped_column(Text, default="", nullable=False)
    decision: Mapped[str] = mapped_column(String(24), default="answer", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    top_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)


class CitationLink(Base, IdMixin, TimestampMixin):
    """引用定位：页码/段落区间与可跳转 deep link。"""

    __tablename__ = "citation_links"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    message_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    chunk_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    page_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paragraph_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paragraph_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deep_link: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class DocAcl(Base, IdMixin, TimestampMixin):
    """文档 ACL 维度：角色、部门、用户与最低密级，与既有 visibility 叠加生效。"""

    __tablename__ = "doc_acl"
    __table_args__ = (
        UniqueConstraint("tenant_id", "document_id", "subject_type", "subject", name="uq_doc_acl"),
    )

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(24), default="role", nullable=False)
    subject: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    permission: Mapped[str] = mapped_column(String(16), default="read", nullable=False)
    classification_min: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)


class AclDenial(Base, IdMixin, TimestampMixin):
    """检索期越权拒绝记录：谁、想读哪份文档、为什么被拒。"""

    __tablename__ = "acl_denials"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)


class KgEntity(Base, IdMixin, TimestampMixin):
    """知识图谱实体：名称、类型与属性。"""

    __tablename__ = "kg_entities"
    __table_args__ = (UniqueConstraint("tenant_id", "name", "type", name="uq_kg_entity"),)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    type: Mapped[str] = mapped_column(String(40), default="concept", nullable=False)
    props: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class KgRelation(Base, IdMixin, TimestampMixin):
    """知识图谱关系：同块共现或人工标注，带权重。"""

    __tablename__ = "kg_relations"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    from_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    to_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    relation: Mapped[str] = mapped_column(String(60), default="co_occurs", nullable=False)
    weight: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)


class EvalSet(Base, IdMixin, TimestampMixin):
    """评测集：合成或导入的问题、标准答案与参考文档。"""

    __tablename__ = "eval_sets"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    question_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="synthetic", nullable=False)
    # 语料说明：这批题出自哪些文档、谁标注、口径是什么。导入客户集时必须写清，
    # 否则同一个指标换个语料就不可比。
    corpus_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class EvalItem(Base, IdMixin, TimestampMixin):
    """单条评测问题；kind=negative 表示语料外问题，用于测拒答准确率。"""

    __tablename__ = "eval_items"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    set_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    expected_answer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    expected_doc_ids: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    # 金标准事实：把标准答案拆成若干条「必须出现的事实」。
    # 逐条比对比整段文本相似度稳定得多——换个说法不影响判定，漏掉关键数字必须扣分。
    gold_facts: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    # 出处锚点：文档标题 + 段落/条款定位，供人工复核标准答案是否真的写在语料里。
    source_ref: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="positive", nullable=False)


class EvalRun(Base, IdMixin, TimestampMixin):
    """评测运行：Recall@5、引用正确率、拒答准确率与逐题明细。"""

    __tablename__ = "eval_runs"

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    set_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    recall5: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    citation_precision: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    refusal_accuracy: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    # 答案正确率：金标准事实被答案覆盖的比例（满分 1.0）。
    # 与召回率分开记：召回对但答错，是两件不同的事，混在一起就看不出问题在哪。
    answer_accuracy: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    judge_mode: Mapped[str] = mapped_column(
        String(32), default="retrieval-only", nullable=False
    )
    avg_latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="completed", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
