-- RAG 能力域补充索引（表与列由 ORM 元数据创建）
CREATE INDEX IF NOT EXISTS ix_kb_tenant_status ON knowledge_bases (tenant_id, status);
CREATE INDEX IF NOT EXISTS ix_doc_bases_base ON document_bases (tenant_id, base_id);
CREATE INDEX IF NOT EXISTS ix_doc_tags_tag ON doc_tags (tenant_id, tag);
CREATE INDEX IF NOT EXISTS ix_kg_entities_type ON kg_entities (tenant_id, type);
CREATE INDEX IF NOT EXISTS ix_rerank_search ON rerank_results (tenant_id, search_id);
CREATE INDEX IF NOT EXISTS ix_answer_decisions_tenant ON answer_decisions (tenant_id, decision);
