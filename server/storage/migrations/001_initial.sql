CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('001_initial', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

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
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    agent_id TEXT REFERENCES agents(id),
    claim_id TEXT REFERENCES claims(id),
    payload_json TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_project_seq ON events(project_id, seq);
