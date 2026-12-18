# Platform Database Schema (`platform_db`)

The platform PostgreSQL database stores multi-user platform metadata (accounts, sessions, tokens, sanitized migration history, activity logs, and administrative audit logs). It is completely separate from the source and target databases that users migrate.

When `DATABASE_URL` is unset, the platform database is disabled and existing Demo, Mode 1, and Mode 2 features continue working without PostgreSQL.

## Connection & Migrations

- Local Docker container: `platform_db` in `docker-compose.yml` (PostgreSQL 16, port `5433`, named volume `platform_db_data`).
- Example connection string: `postgresql+psycopg2://platform_migrator:platform_pass@localhost:5433/platform_db`.
- `postgres://` and `postgresql://` prefixes are normalized automatically to `postgresql+psycopg2://`.
- Apply migrations manually from `db_migrator/`:
  - `python -m alembic upgrade head` (or `python -m platform_db.database upgrade`)
  - Roll back: `python -m alembic downgrade base`

## Tables

| Table | Purpose | Key Columns & Constraints |
|---|---|---|
| `users` | Registered user accounts | `id` (UUID PK), `email` (unique lowercase, `ck_users_email_lowercase`), `display_name`, `password_hash`, `role` (`USER` / `ADMIN` / `OWNER`, default `USER`), `email_verified_at`, `is_active`, `last_login_at`, `deleted_at`, `created_at`, `updated_at` |
| `sessions` | Active authenticated sessions | `id` (UUID PK), `user_id` (FK `users.id` cascade), `token_hash` (unique), `created_at`, `expires_at`, `last_seen_at`, `revoked_at`, `user_agent` |
| `auth_tokens` | Single-use auth verification & reset tokens | `id` (UUID PK), `user_id` (FK `users.id` cascade), `purpose` (`EMAIL_VERIFY` / `PASSWORD_RESET` / `EMAIL_CHANGE`), `token_hash` (unique), `new_email`, `expires_at`, `used_at`, `created_at` |
| `migration_history` | Per-user Mode 1 / Mode 2 run history | `id` (UUID PK), `user_id` (FK `users.id` cascade), `run_type`, `mode`, `source_db_type`, `target_db_type`, `source_db_name`, `target_db_name`, `same_server`, `status`, table/row counters, `started_at`, `finished_at`, `duration_ms`, `table_results` (sanitized `JSONB`) |
| `activity_logs` | Append-only user, DB connection, migration, validation & admin activity log | `id` (UUID PK), `user_id` (FK `users.id` set null, nullable), `event_type`, `action_description`, `source_db_type`, `target_db_type`, `status`, `started_at`, `completed_at`, `duration_ms`, `tables_processed`, `rows_processed`, `validation_summary` (sanitized `JSONB`), `error_summary`, `details` (sanitized `JSONB`), `ip_hash`, `created_at` (plus composite indexes `(user_id, created_at)` and `(event_type, created_at)`) |
| `audit_log` | Append-only administrative & security log | `id` (UUID PK), `actor_user_id` (FK `users.id` restrict), `action`, `target_user_id` (FK `users.id` set null, nullable), `details` (sanitized `JSONB`), `created_at` |

## Privacy & Security Guarantees

- External database passwords, usernames, hostnames, ports, full connection strings, and customer row data are **never** stored in any column or `JSONB` payload.
- Session tokens and verification/reset tokens are stored only as hashes (`token_hash`).
- `audit_log` and `activity_logs` are append-only (updates and deletes are blocked).
- Phase 6 (Admin Dashboard) uses the existing Phase 2–5 PostgreSQL schema with no extra schema migration, querying aggregates (`COUNT`, `GROUP BY`) and joined user metadata (`LEFT OUTER JOIN`) without N+1 queries.
- Phase 7 (User Dashboard) reuses the existing `users`, `migration_history`, and `activity_logs` tables with no extra schema migration, enforcing `user_id == authenticated_user.id` filtering on all personal dashboard, migration, validation, and database activity queries.
- Phase 8 (Multi-Tenant Isolation & Restart Recovery) adds Alembic revision `20261218_0003` extending `migration_history` with `created_by_app` (`Boolean`), `error_summary` (`String(500)`, nullable, sanitized), and `extra_target_tables` (sanitized `JSONB` list of table names).
  - **Mode 1 PostgreSQL History**: Authenticated Mode 1 runs save to and query from PostgreSQL (`PostgresHistoryAdapter` in `web/history_store.py`) scoped strictly by `user_id` and `mode = 'MODE1'`, stripping hostnames, ports, usernames, passwords, and row data.
  - **Legacy SQLite Migration**: `migrate_sqlite_history_to_postgres` (and `POST /api/history/import-legacy`, `OWNER`-only) idempotently imports existing `data/history.db` runs while sanitizing errors and stripping connection hosts/ports. Local `SQLiteHistoryAdapter` remains active only when PostgreSQL is unconfigured (`DATABASE_URL` unset).
  - **Startup Restart Recovery**: On application startup (`_app_lifespan`), `recover_interrupted_jobs` (`platform_db/recovery.py`) idempotently marks any `MigrationHistory` row stuck in `RUNNING` state as `INTERRUPTED` with a UTC `finished_at`, computed `duration_ms`, and sanitized explanation, leaving `SUCCESS`, `PARTIAL`, and `FAILED` rows untouched.
