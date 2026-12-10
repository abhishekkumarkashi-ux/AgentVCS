CREATE TABLE IF NOT EXISTS human_tokens (
    id TEXT PRIMARY KEY,
    human_id TEXT NOT NULL REFERENCES humans(id) ON DELETE CASCADE,
    label TEXT NOT NULL DEFAULT 'default',
    token_hash TEXT NOT NULL UNIQUE,
    token_prefix TEXT NOT NULL,
    created_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    revoked_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    revoke_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_human_tokens_human
    ON human_tokens(human_id, revoked_at);
CREATE INDEX IF NOT EXISTS idx_human_tokens_hash
    ON human_tokens(token_hash);

INSERT OR IGNORE INTO human_tokens (
    id, human_id, label, token_hash, token_prefix, created_by, created_at
)
SELECT
    'tok_init_' || id,
    id,
    'initial',
    token_hash,
    'legacy',
    id,
    created_at
FROM humans;

CREATE TABLE IF NOT EXISTS auth_audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    actor_human_id TEXT REFERENCES humans(id) ON DELETE SET NULL,
    target_human_id TEXT REFERENCES humans(id) ON DELETE SET NULL,
    token_id TEXT,
    metadata_json TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_audit_ts
    ON auth_audit_events(ts DESC, id DESC);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('007_phase7_tokens_and_audit', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
