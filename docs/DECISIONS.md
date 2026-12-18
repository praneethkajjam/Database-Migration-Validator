# Architecture & Product Decisions

1. **External connection privacy (no hostnames, ports, or usernames stored)**
   - The platform PostgreSQL tables (`migration_history`, `activity_logs`, `audit_log`) never store external database hostnames, ports, usernames, passwords, full connection strings, or customer table row data.
   - Only database dialects (`source_db_type`, `target_db_type`), database names, sanitized per-table validation counts/statuses, and sanitized error summaries are persisted.

2. **Email delivery via HTTPS API (`brevo` / `resend`), SMTP not used**
   - Transactional email uses pluggable `EmailSender` HTTPS REST adapters (`brevo` and `resend` via `httpx`) instead of SMTP because Render's free tier blocks outbound SMTP ports.
   - `EMAIL_PROVIDER=console` prints messages and verification links to stdout and is permitted **only** when `APP_ENV=local`. Staging and production fail registration/resets clearly if a real HTTPS provider (`brevo` or `resend` with `EMAIL_API_KEY` and `EMAIL_FROM`) is missing.

3. **Demo stays public without login**
   - Mode 3 (the interactive SQLite demo reached via **Try demo** in the header), the landing page, `/health`, the theme toggle, and static assets remain publicly accessible without authentication.

4. **`AUTH_REQUIRED` behavior & local compatibility**
   - `AUTH_REQUIRED` defaults to `false` when `APP_ENV=local` (and in tests), and defaults to `true` when `APP_ENV` is `staging` or `production`.
   - When `AUTH_REQUIRED=true`, Mode 1 and Mode 2 pages redirect logged-out visitors to `/login` and their API endpoints return `401`, and the server refuses to start if `DATABASE_URL` is unconfigured. When `AUTH_REQUIRED=false`, local Demo, Mode 1, Mode 2, and local `data/history.db` continue working as before.

5. **Role-Based Access Control (`USER` / `ADMIN` / `OWNER`) & `OWNER_EMAIL` design**
   - **Three fixed roles**: `USER` (default for every public registration, regardless of any client-supplied payload), `ADMIN` (accesses `/api/admin/*` and `/admin`, can inspect users and enable/disable `USER` accounts, **cannot** appoint/remove admins, manage other admins/owner, or self-promote), and `OWNER` (full administrative permissions plus exclusive `/api/owner/*` rights to appoint or revoke `ADMIN` accounts).
   - **Single designated `OWNER` via `OWNER_EMAIL`**: Public registration and role APIs can never assign `OWNER`. Instead, `sync_owner_role()` (run on app startup, email verification, login, and `python -m auth.rbac init-owner`) promotes the verified, active account matching `OWNER_EMAIL` to `OWNER` and demotes any stale `OWNER` account to `USER`. `require_owner` also enforces `user.email == OWNER_EMAIL` when `OWNER_EMAIL` is set.
   - **Server-side authorization & data isolation**: Protected routes enforce FastAPI dependencies (`require_authenticated_user`, `require_admin`, `require_owner`) and server-side ownership checks (`assert_owns_resource`) rather than trusting client-supplied IDs or frontend visibility. Self-role modification is blocked across `PATCH /api/profile` and all role endpoints.

6. **Centralized Activity Tracking & Append-Only Audit Logging (Phase 5)**
   - **Unified `audit/` service**: Auth, profile, DB connection tests (`DB_CONNECT_SOURCE`/`TARGET`/`SERVER`), Mode 1/2 migrations (`MIGRATION_STARTED`/`MIGRATION_COMPLETED`), validations (`VALIDATION_STARTED`/`VALIDATION_COMPLETED`), and admin/owner actions (`AuditLog` + `ADMIN_*` `ActivityLog`) flow through `audit/service.py`.
   - **Immutability & failure isolation**: Both `activity_logs` and `audit_log` enforce SQLAlchemy `before_update`/`before_delete` append-only guards, and HTTP `PATCH`/`PUT`/`DELETE` mutation attempts return `403`. Logging uses isolated exception-safe transactions so logging errors never crash migrations, validation, or authentication.
   - **Strict credential/data scrubbing**: `audit/sanitizer.py` strips explicit secrets, URI/DSN credentials, `password=`/`Bearer` patterns, SQL `VALUES (...)` clauses, and forbidden metadata keys (`password`, `host`, `port`, `username`, `connection_string`, `rows`, `sql`, `params`) before persisting.
   - **Protected query endpoints**: Users query only their own paginated activity (`/api/user/activity`, `/api/user/activity/{id}`); `ADMIN` and `OWNER` query platform-wide filtered activity (`/api/admin/activity`), statistics (`/api/admin/activity/stats`), and `audit_log` (`/api/admin/audit`).

7. **Admin Dashboard Architecture & RBAC Boundaries (Phase 6)**
   - **Dashboard pages**: Sidebar-navigated `#admin-view` with **Overview**, **User Management**, **Migration Monitoring**, **Activity Logs**, and **Administrator Management** (`OWNER`-only in both UI visibility and backend `/api/owner/*` enforcement).
   - **Backend query efficiency & API reuse**: Reuses Phase 4/5 RBAC and audit endpoints (`/api/admin/users`, `/api/admin/users/{id}/status`, `/api/admin/activity`, `/api/admin/activity/stats`, `/api/admin/audit`, `/api/owner/admins*`) while adding `GET /api/admin/overview` and `GET /api/admin/migrations` (+ detail). All statistics and per-user migration counts use SQL aggregate queries and joins (no N+1 queries, no hardcoded demo stats).
   - **Permission model**: `ADMIN` monitors platform activity/migrations and activates/deactivates `USER` accounts; `ADMIN` cannot modify `OWNER` or other `ADMIN` accounts, appoint/remove admins, or self-promote. `OWNER` exclusively appoints and removes `ADMIN` roles.

8. **User Dashboard & Strictly Isolated Personal APIs (Phase 7)**
   - **Unified `auth/user_router.py` & `audit/router.py` endpoints**: Exposes `GET /dashboard`, `GET /api/user/dashboard`, `GET/PATCH /api/user/profile`, `GET /api/user/migrations`, `GET /api/user/migrations/{migration_id}`, `GET /api/user/migrations/{migration_id}/validation`, and `GET /api/user/activity` (`category=database|all`, `search`, status/type/date filters, pagination).
   - **Strict ownership & protected-field enforcement**: Every endpoint derives `user.id` strictly from the server-side session (`require_authenticated_user`) and verifies `record.user_id == user.id` (returning `404` for inaccessible/nonexistent migration IDs to prevent enumeration). `PATCH /api/user/profile` and `PATCH /api/profile` explicitly block client attempts to set `role` or protected account fields (`is_active`, `email_verified`, `email_verified_at`, `deleted_at`, `password_hash`) with HTTP `403`, and handle duplicate emails safely without leaking account existence.
   - **Sanitized persistence & read-only auditing**: Mode 1/2 runs persist sanitized metadata (`dialect`, DB name, counts, sanitized per-table validation results, never host/port/user/password or row data) into `migration_history` when `DATABASE_URL` is configured, while read-only dashboard views do not generate unnecessary audit noise.
