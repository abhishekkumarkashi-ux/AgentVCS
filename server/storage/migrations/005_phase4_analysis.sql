CREATE TABLE IF NOT EXISTS analysis_file_cache (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    analysis_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id, path)
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    file_count INTEGER NOT NULL,
    parsed_count INTEGER NOT NULL,
    reused_count INTEGER NOT NULL,
    graph_json TEXT NOT NULL,
    contracts_json TEXT NOT NULL,
    changes_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analysis_runs_project_created
    ON analysis_runs(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS analysis_notice_deliveries (
    snapshot_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    PRIMARY KEY (snapshot_id, agent_id)
);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('005_phase4_analysis', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
