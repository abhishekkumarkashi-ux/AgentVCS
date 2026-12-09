CREATE TABLE IF NOT EXISTS project_members (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    human_id TEXT NOT NULL REFERENCES humans(id) ON DELETE CASCADE,
    granted_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    granted_at TEXT NOT NULL,
    PRIMARY KEY (project_id, human_id)
);
CREATE INDEX IF NOT EXISTS idx_project_members_human
    ON project_members(human_id, project_id);

INSERT OR IGNORE INTO project_members (project_id, human_id, granted_by, granted_at)
SELECT DISTINCT project_id, human_id, NULL, strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
FROM agents;

INSERT OR IGNORE INTO project_members (project_id, human_id, granted_by, granted_at)
SELECT projects.id, humans.id, NULL, strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
FROM projects CROSS JOIN humans
WHERE humans.is_admin = 1;

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('003_project_members', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
