CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS salesforce_chat_sessions (
    session_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    draft JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS salesforce_chat_turns (
    session_id TEXT NOT NULL,
    turn_key TEXT NOT NULL,
    message TEXT NOT NULL,
    response JSONB,
    PRIMARY KEY (session_id, turn_key)
);

CREATE TABLE IF NOT EXISTS salesforce_zoho_links (
    state TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_chunks (
    chunk_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding VECTOR,
    search_document TSVECTOR,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS policy_chunks_search_gin
    ON policy_chunks USING gin (search_document);

CREATE TABLE IF NOT EXISTS employee_policy_chunks (
    employee_key TEXT NOT NULL,
    document_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    source TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding vector(256),
    search_document TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    PRIMARY KEY (employee_key, document_id, chunk_id)
);

CREATE INDEX IF NOT EXISTS employee_policy_chunks_search_gin
    ON employee_policy_chunks USING gin (search_document);

CREATE INDEX IF NOT EXISTS employee_policy_chunks_embedding_hnsw
    ON employee_policy_chunks USING hnsw (embedding vector_cosine_ops)
    WHERE embedding IS NOT NULL;

CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    action TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL
);
