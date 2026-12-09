CREATE TABLE IF NOT EXISTS contracts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    claim_id TEXT REFERENCES claims(id),
    agent_id TEXT NOT NULL REFERENCES agents(id),
    target TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('signature', 'route', 'schema', 'config', 'other')),
    before_text TEXT,
    after_text TEXT,
    expected_impact TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'committed', 'merged')),
    blast_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contracts_project_created
    ON contracts(project_id, created_at);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    reasoning TEXT NOT NULL,
    related_files_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_project_created
    ON decisions(project_id, created_at);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('002_phase2_coordination', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
