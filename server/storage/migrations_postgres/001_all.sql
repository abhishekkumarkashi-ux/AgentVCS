CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);
INSERT INTO schema_migrations (version, applied_at)
VALUES ('001_initial', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS humans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    repo_url TEXT,
    default_branch TEXT NOT NULL DEFAULT 'main',
    config_json TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (name, repo_url)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_name_repo
    ON projects(name, COALESCE(repo_url, ''));

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    human_id TEXT NOT NULL REFERENCES humans(id),
    tool TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT 'default',
    last_seen TEXT,
    UNIQUE (project_id, human_id, tool, label)
);
CREATE INDEX IF NOT EXISTS idx_agents_project ON agents(project_id);

CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    branch TEXT,
    base_sha TEXT,
    task TEXT,
    intent TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('active', 'stale', 'done', 'abandoned', 'pending_approval')
    ),
    lease_expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    released_at TEXT,
    summary TEXT,
    forced_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_claims_project_status ON claims(project_id, status);
CREATE INDEX IF NOT EXISTS idx_claims_agent_status ON claims(agent_id, status);
CREATE INDEX IF NOT EXISTS idx_claims_lease ON claims(status, lease_expires_at);

CREATE TABLE IF NOT EXISTS claim_paths (
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('exclusive', 'shared')),
    PRIMARY KEY (claim_id, path)
);
CREATE INDEX IF NOT EXISTS idx_claim_paths_path ON claim_paths(path);

CREATE TABLE IF NOT EXISTS path_policies (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    pattern TEXT NOT NULL,
    policy TEXT NOT NULL CHECK (policy = 'protected'),
    PRIMARY KEY (project_id, pattern)
);

CREATE TABLE IF NOT EXISTS notices (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    to_agent TEXT NOT NULL REFERENCES agents(id),
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_notices_to_unread ON notices(to_agent, read_at);

CREATE TABLE IF NOT EXISTS events (
    seq BIGSERIAL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    agent_id TEXT REFERENCES agents(id),
    claim_id TEXT REFERENCES claims(id),
    payload_json TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_project_seq ON events(project_id, seq);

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

INSERT INTO schema_migrations (version, applied_at)
VALUES ('002_phase2_coordination', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS project_members (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    human_id TEXT NOT NULL REFERENCES humans(id) ON DELETE CASCADE,
    granted_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY (project_id, human_id)
);
CREATE INDEX IF NOT EXISTS idx_project_members_human
    ON project_members(human_id, project_id);

INSERT INTO schema_migrations (version, applied_at)
VALUES ('003_project_members', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    delivery_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    received_at TEXT NOT NULL,
    processed INTEGER NOT NULL CHECK (processed IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_project_payload
    ON webhook_deliveries(project_id, payload_sha256);
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_received
    ON webhook_deliveries(received_at);

INSERT INTO schema_migrations (version, applied_at)
VALUES ('004_phase3_webhooks', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;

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

INSERT INTO schema_migrations (version, applied_at)
VALUES ('005_phase4_analysis', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;

ALTER TABLE events ADD COLUMN IF NOT EXISTS event_version INTEGER NOT NULL DEFAULT 1;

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

INSERT INTO schema_migrations (version, applied_at)
VALUES ('006_phase5_intelligence', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;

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

CREATE TABLE IF NOT EXISTS auth_audit_events (
    id BIGSERIAL PRIMARY KEY,
    event_type TEXT NOT NULL,
    actor_human_id TEXT REFERENCES humans(id) ON DELETE SET NULL,
    target_human_id TEXT REFERENCES humans(id) ON DELETE SET NULL,
    token_id TEXT,
    metadata_json TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_audit_ts
    ON auth_audit_events(ts DESC, id DESC);

INSERT INTO schema_migrations (version, applied_at)
VALUES ('007_phase7_tokens_and_audit', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;
