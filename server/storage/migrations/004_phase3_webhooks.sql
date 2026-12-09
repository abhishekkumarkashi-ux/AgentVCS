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

INSERT OR IGNORE INTO schema_migrations (version, applied_at)
VALUES ('004_phase3_webhooks', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
