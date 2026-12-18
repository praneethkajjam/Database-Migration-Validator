# Architecture & Product Decisions

1. **External connection privacy (no hostnames, ports, or usernames stored)**
   - The platform PostgreSQL tables (`migration_history`, `activity_logs`, `audit_log`) never store external database hostnames, ports, usernames, passwords, full connection strings, or customer table row data.
   - Only database dialects (`source_db_type`, `target_db_type`), database names, sanitized per-table validation counts/statuses, and sanitized error summaries are persisted.

2. **Email provider selection (undecided)**
   - `EMAIL_PROVIDER`, `EMAIL_API_KEY`, and `EMAIL_FROM` are currently placeholders in `platform_db/config.py` and `.env.example`.
   - The concrete transactional email provider will be finalized in Phase 3 before implementing registration email verification and password reset delivery.

3. **Demo stays public without login *(pending owner confirmation)***
   - Mode 3 (the interactive SQLite demo reached via **Try demo** in the header) remains publicly accessible without signing in so visitors can evaluate the validator immediately with zero setup.
   - Please confirm whether you want Demo to stay public permanently or require authentication later.
