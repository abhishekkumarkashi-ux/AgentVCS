CREATE TABLE IF NOT EXISTS agent_capabilities (
    agent_id TEXT PRIMARY KEY REFERENCES agents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    declared_skills_json TEXT NOT NULL DEFAULT '[]',
    max_concurrent_tasks INTEGER NOT NULL DEFAULT 2 CHECK (max_concurrent_tasks >= 1),
    availability_status TEXT NOT NULL DEFAULT 'available' CHECK (
        availability_status IN ('available', 'busy', 'unavailable', 'offline')
    ),
    metadata_json TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_capabilities_project
    ON agent_capabilities(project_id, availability_status);

CREATE TABLE IF NOT EXISTS execution_plans (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('draft', 'pending_approval', 'approved', 'active', 'paused', 'completed', 'failed', 'cancelled')
    ),
    created_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    approved_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    approved_at TEXT,
    config_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_execution_plans_project_status
    ON execution_plans(project_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS orchestration_tasks (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES execution_plans(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    parent_task_id TEXT REFERENCES orchestration_tasks(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
    required_capabilities_json TEXT NOT NULL DEFAULT '[]',
    relevant_files_json TEXT NOT NULL DEFAULT '[]',
    priority INTEGER NOT NULL DEFAULT 50 CHECK (priority >= 1 AND priority <= 100),
    estimated_complexity TEXT NOT NULL DEFAULT 'medium' CHECK (estimated_complexity IN ('low', 'medium', 'high')),
    risk_level TEXT NOT NULL DEFAULT 'medium' CHECK (risk_level IN ('low', 'medium', 'high', 'critical')),
    status TEXT NOT NULL CHECK (
        status IN ('proposed', 'ready', 'assigned', 'in_progress', 'blocked', 'review', 'completed', 'failed', 'cancelled')
    ),
    assigned_agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    lease_expires_at TEXT,
    last_heartbeat_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    failure_count INTEGER NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
    blocker_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orchestration_tasks_plan_status
    ON orchestration_tasks(plan_id, status, priority DESC);
CREATE INDEX IF NOT EXISTS idx_orchestration_tasks_agent
    ON orchestration_tasks(project_id, assigned_agent_id, status);

CREATE TABLE IF NOT EXISTS task_dependencies (
    task_id TEXT NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    depends_on_task_id TEXT NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    dependency_kind TEXT NOT NULL DEFAULT 'completion' CHECK (
        dependency_kind IN ('completion', 'contract', 'integration')
    ),
    PRIMARY KEY (task_id, depends_on_task_id),
    CHECK (task_id != depends_on_task_id)
);
CREATE INDEX IF NOT EXISTS idx_task_dependencies_upstream
    ON task_dependencies(depends_on_task_id);

CREATE TABLE IF NOT EXISTS task_assignments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('recommended', 'manual', 'auto_approved')),
    status TEXT NOT NULL CHECK (status IN ('active', 'rejected', 'superseded', 'revoked', 'completed')),
    score DOUBLE PRECISION,
    rationale_json TEXT NOT NULL DEFAULT '{}',
    assigned_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_task_assignments_task_status
    ON task_assignments(task_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_task_assignments_agent_status
    ON task_assignments(agent_id, status);

CREATE TABLE IF NOT EXISTS task_progress_events (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    event_kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    idempotency_key TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_progress_task_created
    ON task_progress_events(task_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_task_progress_idem
    ON task_progress_events(task_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS approval_requests (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    parameters_sha256 TEXT NOT NULL,
    risk_level TEXT NOT NULL CHECK (risk_level IN ('low', 'medium', 'high', 'critical')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'consumed')),
    requested_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    requested_by_agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    decided_by TEXT REFERENCES humans(id) ON DELETE SET NULL,
    decision_note TEXT,
    expires_at TEXT NOT NULL,
    decided_at TEXT,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_approval_requests_project_status
    ON approval_requests(project_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_approval_requests_lookup
    ON approval_requests(project_id, action_type, resource_id, status);

CREATE TABLE IF NOT EXISTS validation_runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    command_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'timed_out', 'blocked')),
    exit_code INTEGER,
    duration_ms DOUBLE PRECISION,
    output_excerpt TEXT,
    checks_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_validation_runs_task_created
    ON validation_runs(task_id, created_at DESC);

CREATE TABLE IF NOT EXISTS orchestration_events (
    id BIGSERIAL PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    plan_id TEXT REFERENCES execution_plans(id) ON DELETE CASCADE,
    task_id TEXT REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orchestration_events_project_id
    ON orchestration_events(project_id, id DESC);

INSERT INTO schema_migrations (version, applied_at)
VALUES ('008_phase11_orchestration', to_char(timezone('UTC', now()), 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))
ON CONFLICT DO NOTHING;
