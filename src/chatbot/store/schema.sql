-- Application source of truth. DBOS keeps its own _dbos_sys schema separately.

CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    seq_counter BIGINT      NOT NULL DEFAULT 0,   -- last assigned per-conversation seq
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
    id              BIGSERIAL PRIMARY KEY,
    conversation_id TEXT        NOT NULL REFERENCES conversations(id),
    role            TEXT        NOT NULL,   -- 'user' | 'assistant'
    content         TEXT        NOT NULL,
    seq             BIGINT      NOT NULL,
    status          TEXT        NOT NULL,   -- 'pending' | 'claimed' | 'answered' | 'superseded'
    claimed_by      TEXT,                   -- workflow_id that atomically claimed this message
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, seq)
);

-- Idempotent for pre-existing databases.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS claimed_by TEXT;

CREATE INDEX IF NOT EXISTS idx_messages_pending
    ON messages (conversation_id, seq)
    WHERE role = 'user' AND status = 'pending';

CREATE INDEX IF NOT EXISTS idx_messages_since
    ON messages (conversation_id, seq);
