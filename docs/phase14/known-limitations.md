# Phase 14 Known Limitations

1. **License File Pending Owner Decision:** No `LICENSE` file exists in the repository; maintainers must choose and commit a license before public distribution on GitHub Releases or PyPI.
2. **Interactive Client Verification Gaps:**
   - **OpenAI Codex CLI (`codex-cli 0.177.0-alpha.2.1`):** Verified live across 5 real multi-agent `stdio` turns (`demo.phase12_codex_validation`).
   - **Claude Code (`2.1.345`):** CLI binary present locally, but `claude auth status` reports `loggedIn: false`; live interactive LLM session remains **UNVERIFIED**.
   - **VS Code GitHub Copilot:** MCP templates validated, but GUI host interaction cannot be driven headlessly and remains **UNVERIFIED**.
3. **Advisory File Coordination Beyond VCS/Git:** MCP claims and Git hooks block conflicting edits from cooperating MCP agents and Git commits/pushes, but AgentVCS does not enforce kernel-level mandatory file locks against uncooperative processes writing directly to disk.
4. **Database Scaling Model:** Default SQLite WAL targets single-node local volumes (must not sit on shared multi-writer network filesystems). Multi-process / shared-host deployments require PostgreSQL (`AGENTVCS_DATABASE_URL`), where write transactions still serialize through a single advisory write lock (`_ADVISORY_WRITE_LOCK_KEY`) to preserve atomic file overlap checks.
5. **External Network / Cloud Services:** No built-in TLS termination or per-IP HTTP rate limiting (deploy behind TLS reverse proxy or private network); real external GitHub.com webhook deliveries and independent third-party penetration testing have not been executed.
