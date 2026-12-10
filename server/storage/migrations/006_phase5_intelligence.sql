ALTER TABLE events ADD COLUMN event_version INTEGER NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS merge_forecasts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_branch TEXT NOT NULL,
    target_branch TEXT NOT NULL,
    created_at TEXT NOT NULL,
    report_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_merge_forecasts_project_created
    ON merge_forecasts(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS intelligence_observations (
    evidence_key TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL
);

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('006_phase5_intelligence', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
