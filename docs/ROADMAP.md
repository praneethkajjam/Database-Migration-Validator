# Multi-User Platform Roadmap

This document tracks the 10-phase upgrade of **Database Migration Validator** from a single-instance utility into a multi-user platform, developed on branch `multiuser-platform` while keeping `main` and live production (`https://database-migration-validator.onrender.com`) untouched until Phase 10.

## Core Rules
- Complete and test one phase at a time before moving to the next.
- Never modify `main`, push to `main`, touch `.venv/`, or commit secrets/credentials.
- Never log or store database passwords, full connection strings, or customer row data.
- Use established libraries for security (`argon2`/`bcrypt`, CSPRNG tokens, CSRF protection, rate limiting).
- Keep existing Demo (Mode 3), Mode 1, and Mode 2 features working across every phase, verified with `pytest -v`.

## Phases

1. **[Done] Phase 1 — Git setup & baseline**
   Created `multiuser-platform` from `main`, verified clean baseline `pytest -v`, audited Render deployment configuration, and added `docs/ROADMAP.md`.

2. **[Done] Phase 2 — PostgreSQL platform database & environment configuration**
   Added `pydantic-settings` config (`platform_db/config.py`) with URL normalization and secret masking, local `platform_db` PostgreSQL 16 Docker service (port `5433`), SQLAlchemy 2.x schema (`platform_db/models.py`) + initial Alembic migration (`20261218_0001`), optional connection pooling (`platform_db/database.py`), `GET /health`, tests, `docs/DATABASE.md`, and `docs/DECISIONS.md`.

3. **[Done] Phase 3 — Authentication**
   Implemented Argon2id password hashing, SHA-256 hashed server sessions & auth tokens, CSRF protection, per-IP/email rate limiting & failed-login cooldowns, pluggable `console` (local only) / `brevo` / `resend` HTTPS email delivery, auth/profile FastAPI endpoints, `AUTH_REQUIRED` access guards, security headers, and auth/profile UI views.

4. **[Done] Phase 4 — Role-based access control (`USER` / `ADMIN` / `OWNER`)**
   Implemented `auth/rbac.py` and `auth/admin_router.py` with `USER`/`ADMIN`/`OWNER` permissions, `OWNER_EMAIL` exclusive owner synchronization, reusable server-side dependencies (`require_authenticated_user`, `require_admin`, `require_owner`), self-role modification blocks, `ADMIN` vs `OWNER` hierarchy enforcement, and per-user data/job ownership isolation (`assert_owns_resource`).

5. **[Done] Phase 5 — Activity tracking & audit logging**
   Extended `activity_logs` via Alembic migration `20261218_0002` with dialects, timestamps, duration, table/row counts, `validation_summary`, `error_summary`, and append-only immutability guards; built `audit/` (`sanitizer.py`, `service.py`, `router.py`) tracking auth/profile, DB connection tests, migrations, validations, and admin/owner actions with protected paginated user/admin query and stats APIs.

6. **[Done] Phase 6 — Admin dashboard**
   Implemented `GET /api/admin/overview`, `GET /api/admin/migrations` (+ detail), enhanced `GET /api/admin/users` (search/role/status filters + bulk migration counts, zero N+1), and responsive sidebar-navigated Admin Dashboard UI (`Overview`, `User Management`, `Migration Monitoring`, `Activity Logs`, and `OWNER`-only `Administrator Management`) with loading, empty, error, and detail modal states.

7. **[Done] Phase 7 — User dashboard**
   Implemented `auth/user_router.py` and enhanced `audit/router.py` with strictly session-isolated endpoints (`GET /api/user/dashboard`, `GET/PATCH /api/user/profile`, `GET /api/user/migrations`, `GET /api/user/migrations/{migration_id}`, `GET /api/user/migrations/{migration_id}/validation`, `GET /api/user/activity`, and `GET /dashboard`), persisting sanitized Mode 1/2 runs to `migration_history` when configured, alongside the responsive 5-tab `#user-view` User Dashboard (`Overview`, `My Profile`, `Migration History`, `Validation Results`, `Database Activity`) with profile editing, protected-field rejection, pagination/filtering, and BOLA/IDOR enforcement.

8. **[Done] Phase 8 — Multi-tenant backend isolation & security hardening**
   Removed shared global `STATE` / `HISTORY_STORE` via per-tenant/session isolation (`web/tenant_state.py`), added cryptographically isolated per-session temporary demo folders (`web/demo_workspace.py`), migrated Mode 1 history to PostgreSQL via `PostgresHistoryAdapter` + safe idempotent legacy SQLite importer (`migrate_sqlite_history_to_postgres`), enforced SSRF and DNS-rebinding protection (`adapters/ssrf.py`), added `NullPool` per-operation connection disposal, added Alembic migration `20261218_0003` with idempotent startup restart recovery (`platform_db/recovery.py`), and added concurrent-user/idempotency/isolation tests (`tests/test_phase8_isolation_security.py`).

9. **[Done] Phase 9 — Comprehensive testing**
   Executed full multi-user E2E verification (`tests/test_phase9_comprehensive.py`, `node --check`, DOM/CSS contracts, live Uvicorn HTTP E2E, and `pytest -v` with `76 passed, 13 skipped` / `0 failed`), fixed missing `complete_password_reset` import in `auth/router.py`, and documented all automated/live/skipped results and limitations in `docs/PHASE9_TEST_REPORT.md`. Live Docker/PostgreSQL integration and Chrome UI walkthrough remain gated for Phase 10 staging.

10. **[In Progress — Staging Prepared / Production Gated] Phase 10 — Render staging & production rollout**
    Added staging-only Blueprint (`render.staging.yaml`), production config guards (`DEBUG`, `TRUSTED_HOSTS`, `CORS_ORIGINS`, `HSTS`), `.env.example`, `docs/ENVIRONMENT_VARIABLES.md`, `docs/DEPLOYMENT_GUIDE.md`, and `docs/PRODUCTION_READINESS_REPORT.md`. Live Render staging provisioning, PostgreSQL migration verification, live browser E2E, and approved production rollout remain pending (Render CLI/credentials unavailable locally; production `main` untouched).
