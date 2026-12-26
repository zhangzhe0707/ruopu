-- 生产向量索引：把分块向量放进独立表，避免与业务列混在一起。
--
-- 维度来自 EMBEDDING_DIM（默认 1024）。pgvector 的列是有维度的，写死的 1536
-- 与真实嵌入模型不一致时，写入会直接报 "expected 1536 dimensions"。
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id VARCHAR(64) PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    tenant_id VARCHAR(64) NOT NULL,
    embedding vector({{embedding_dim}}) NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_chunk_vectors_tenant ON chunk_vectors (tenant_id);
CREATE INDEX IF NOT EXISTS ix_chunk_vectors_hnsw ON chunk_vectors USING hnsw (embedding vector_cosine_ops);
