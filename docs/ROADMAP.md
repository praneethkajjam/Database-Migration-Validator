# Multi-User Platform Roadmap

This document tracks the 10-phase upgrade of **Database Migration Validator** from a single-instance utility into a multi-user platform, developed on branch `multiuser-platform` while keeping `main` and live production (`https://database-migration-validator.onrender.com`) untouched until Phase 10.

## Core Rules
- Complete and test one phase at a time before moving to the next.
- Never modify `main`, push to `main`, touch `.venv/`, or commit secrets/credentials.
- Never log or store database passwords, full connection strings, or customer row data.
- Use established libraries for security (`argon2`/`bcrypt`, CSPRNG tokens, CSRF protection, rate limiting).
- Keep existing Demo (Mode 3), Mode 1, and Mode 2 features working across every phase, verified with `pytest -v`.

## Phases

1. **Phase 1 — Git setup & baseline**
   Create `multiuser-platform` from `main`, verify clean baseline `pytest -v`, audit existing Render deployment configuration, and add `docs/ROADMAP.md`.

2. **Phase 2 — PostgreSQL database & environment configuration**
   Set up PostgreSQL schema on Render (`users`, `sessions`, `migration_history`, `activity_logs`, `audit_log`) and environment variable configuration.

3. **Phase 3 — Authentication**
   Implement registration, email verification via an email service, login/logout, password hashing, session management, forgot/reset password, default `USER` role, profile editing (display name, email with re-verification, password change requiring current password), and self-service account deletion.

4. **Phase 4 — Role-based access control (`USER` / `ADMIN` / `OWNER`)**
   Configure `OWNER` via `OWNER_EMAIL`, restrict admin appointment/removal exclusively to `OWNER`, protect admin routes, and enforce strict per-user data isolation.

5. **Phase 5 — Activity tracking & audit logging**
   Record registration/login events, connection attempts, source/target database dialects, migration/validation outcomes (success/partial/failed), table/row counts, duration, sanitized errors, profile edits, and admin actions.

6. **Phase 6 — Admin dashboard**
   Provide totals and active user counts, migration attempt/success/failure metrics, user management, per-user activity, full searchable/filterable activity history, and `OWNER`-only administrator management.

7. **Phase 7 — User dashboard**
   Provide a user profile page with edit form, personal migration history, run statuses, validation details, and database operation history.

8. **Phase 8 — Multi-tenant backend isolation & security hardening**
   Remove shared global state; isolate jobs, connections, and per-session temporary demo folders (with cleanup) per user; move Mode 1 history from local `history.db` to per-user PostgreSQL records; add SSRF protection blocking private/internal network targets and the app's own database; mark running jobs as interrupted on startup; support concurrent users safely.

9. **Phase 9 — Comprehensive testing**
   Test multi-user registrations, login/logout, RBAC/access restrictions, admin/owner permissions, concurrent migrations, activity logging, server restart recovery, credential security, and full regressions for Demo/Mode 1/Mode 2.

10. **Phase 10 — Render staging & production rollout**
    Configure production environment variables and persistent PostgreSQL, stand up a separate staging service with its own PostgreSQL database, run full end-to-end verification, merge to `main`, deploy production, and invite beta testers.
