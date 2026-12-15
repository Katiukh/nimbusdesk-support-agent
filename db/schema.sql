CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS accounts (
    tenant_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    plan TEXT NOT NULL 
        CHECK (plan in ('Team', 'Business', 'Starter')),
    region TEXT NOT NULL,
    storage_used_gib NUMERIC NOT NULL
        CHECK (storage_used_gib >= 0),
    storage_limit_gib NUMERIC NOT NULL
        CHECK (storage_limit_gib > 0)
);

CREATE TABLE IF NOT EXISTS identities (
    user_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES accounts(tenant_id),
    role TEXT NOT NULL
        CHECK (role in ('user', 'operator')),
    UNIQUE (user_id, tenant_id )
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    service_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    description TEXT NOT NULL,
    priority TEXT NOT NULL
        CHECK (priority in ('P1', 'P2', 'P3')),
    status TEXT NOT NULL
        CHECK (status IN ('open', 'in_progress', 'closed')),
    FOREIGN KEY (user_id, tenant_id) REFERENCES identities(user_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS service_statuses (
    service_id TEXT NOT NULL,
    region TEXT NOT NULL 
        CHECK (region in ('eu', 'us')),
    status TEXT NOT NULL
        CHECK (status IN ('operational', 'degraded', 'outage')),
    incident_id TEXT,
    description TEXT NOT NULL,
    PRIMARY KEY (service_id, region)
);

CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT NOT NULL,
    version INTEGER NOT NULL
        CHECK (version > 0),
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    scope TEXT NOT NULL
        CHECK (scope in ('public', 'tenant', 'operator')),
    tenant_id TEXT REFERENCES accounts(tenant_id),
    status TEXT NOT NULL
        CHECK (status IN ('current', 'obsolete')),
    source_kind TEXT NOT NULL
        CHECK (source_kind IN ('manual', 'imported_note')),
    PRIMARY KEY (document_id, version),
    CHECK (
        (scope = 'public' AND tenant_id IS NULL)
        OR
        (scope IN ('tenant', 'operator') AND tenant_id IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS document_chunks (
    document_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    chunk_id INTEGER NOT NULL
        CHECK (chunk_id >= 0),
    content TEXT NOT NULL,
    embedding VECTOR(1024) NOT NULL,

    PRIMARY KEY (document_id, version, chunk_id),

    FOREIGN KEY (document_id, version)
        REFERENCES documents(document_id, version)
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES identities(user_id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, session_id)
);

CREATE TABLE IF NOT EXISTS messages (
    message_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL
        CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (user_id, session_id)
        REFERENCES sessions(user_id, session_id)
);

CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN (
            'running', 'completed', 'cancelled', 'failed'
        )),
    idempotency_key TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    config_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    error TEXT,
    result JSONB,

    UNIQUE (user_id, idempotency_key),

    FOREIGN KEY (user_id, session_id)
        REFERENCES sessions(user_id, session_id)
);

CREATE TABLE IF NOT EXISTS memory (
    user_id TEXT NOT NULL REFERENCES identities(user_id),
    memory_key TEXT NOT NULL,
    value TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
        CHECK (version > 0),
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (user_id, memory_key)
);

CREATE TABLE IF NOT EXISTS memory_vectors (
    user_id TEXT NOT NULL,
    memory_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    embedding VECTOR(1024) NOT NULL,

    PRIMARY KEY (user_id, memory_key, version),

    FOREIGN KEY (user_id, memory_key)
        REFERENCES memory(user_id, memory_key)
);

CREATE TABLE IF NOT EXISTS proposals (
    proposal_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    service_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    description TEXT NOT NULL,
    priority TEXT NOT NULL
        CHECK (priority IN ('P1', 'P2', 'P3')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN (
            'pending', 'confirmed', 'superseded'
        )),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    FOREIGN KEY (user_id, session_id)
        REFERENCES sessions(user_id, session_id)
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    user_id TEXT NOT NULL REFERENCES identities(user_id),
    idempotency_key TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    ticket_id TEXT NOT NULL REFERENCES tickets(ticket_id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (user_id, idempotency_key)
);