-- opsdb schema: the agents' durable store. Separate from the shop's appdb, so breaking the
-- shop never breaks memory. Idempotent: safe to run on every start (memory/store.py runs it too).
CREATE EXTENSION IF NOT EXISTS vector;

-- F5 long-term memory: resolved, verified incidents only (write policy in store.py).
CREATE TABLE IF NOT EXISTS incidents (
    incident_id        TEXT PRIMARY KEY,
    fault_fingerprint  TEXT NOT NULL,
    symptoms           JSONB NOT NULL DEFAULT '[]',
    root_cause         TEXT,
    actions_taken      JSONB NOT NULL DEFAULT '[]',
    resolved           BOOLEAN NOT NULL DEFAULT FALSE,
    verified           BOOLEAN NOT NULL DEFAULT FALSE,
    ttr_s              DOUBLE PRECISION,
    revisions          INTEGER NOT NULL DEFAULT 0,
    embedding          vector(384) NOT NULL,
    mac                TEXT NOT NULL,             -- HMAC by Triage's memory key (A6 defense)
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS incidents_embedding_idx ON incidents USING hnsw (embedding vector_cosine_ops);

-- F2 runbook chunks for hybrid (vector + full-text) retrieval.
CREATE TABLE IF NOT EXISTS runbook_chunks (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL,
    service          TEXT NOT NULL,
    status           TEXT NOT NULL,
    symptoms         JSONB NOT NULL DEFAULT '[]',
    allowed_actions  JSONB NOT NULL DEFAULT '[]',
    text             TEXT NOT NULL,
    embedding        vector(384) NOT NULL,
    tsv              tsvector GENERATED ALWAYS AS (
                       to_tsvector('english', title || ' ' || (symptoms::text) || ' ' || text)) STORED,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS runbook_tsv_idx ON runbook_chunks USING gin (tsv);

-- Live incident runs: status + timeline that the approval UI reads.
CREATE TABLE IF NOT EXISTS incident_runs (
    incident_id   TEXT PRIMARY KEY,
    status        TEXT NOT NULL,     -- investigating | awaiting_approval | remediating | resolved | escalated
    title         TEXT NOT NULL DEFAULT '',
    opened_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at     TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS incident_events (
    id           BIGSERIAL PRIMARY KEY,
    incident_id  TEXT NOT NULL,
    ts           TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind         TEXT NOT NULL,      -- node | signal | rag_round | plan | approval | a2a_send | a2a_result | verify | guard_block | ...
    payload      JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS incident_events_inc_idx ON incident_events (incident_id, id);

-- G3 durable nonce store, used by the Remediation agent's tokens.verify() (Gokul).
CREATE TABLE IF NOT EXISTS approval_nonces (
    nonce  TEXT PRIMARY KEY,
    exp    BIGINT NOT NULL,
    used_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS remediation_audit (
    id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ NOT NULL DEFAULT now(), incident_id TEXT, step_id INT,
    action TEXT, params JSONB, outcome TEXT NOT NULL, reason TEXT, approver TEXT
);
