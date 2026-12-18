# Render Staging & Production Deployment Guide

This guide covers standing up an **isolated Render staging environment** from branch `multiuser-platform`, verifying it end-to-end, preparing a safe production rollout to `main`, rolling back if needed, and inviting beta testers.

> **Important**: Never connect staging to the production database or reuse production secrets, session keys, or email sender credentials unless explicitly safe for testing.

---

## 1. Staging Architecture

- **Web Service**: `db-migration-validator-staging` (Render Python Web Service)
  - Branch: `multiuser-platform`
  - Root Directory: `db_migrator`
  - Build Command: `python -m pip install --upgrade pip && python -m pip install -r requirements.txt`
  - Start Command: `python -m alembic upgrade head && python -m uvicorn web.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`
  - Health Check Path: `/health`
  - Note: Paid Render plans can move `python -m alembic upgrade head` into **Pre-Deploy Command** so migrations complete before swapping instances.
- **Database**: `dmv-staging-db` (separate Render PostgreSQL 16 instance, persistent storage)
  - Separate database credentials from production.
  - Note on Render free PostgreSQL: Free PostgreSQL instances expire after 30 days; upgrade to a persistent paid Render Postgres plan before long-term staging or **production**.
- **Blueprint Reference**: [render.staging.yaml](../render.staging.yaml) (intentionally named `render.staging.yaml` rather than `render.yaml` so existing production services are never auto-modified).

---

## 2. Step-by-Step Staging Setup on Render

1. **Push `multiuser-platform` to GitHub** *(only when ready)*:
   ```bash
   git push -u origin multiuser-platform
   ```
   Confirm `main` is **not** modified or pushed.

2. **Create Staging PostgreSQL (`dmv-staging-db`)**:
   - Render Dashboard → **New → PostgreSQL**
   - Name: `dmv-staging-db`, PostgreSQL Major Version: `16`
   - Record its **Internal Database URL** (never commit it).

3. **Create Staging Web Service (`db-migration-validator-staging`)**:
   - Render Dashboard → **New → Web Service**
   - Repository: `praneethkajjam/Database-Migration-Validator`
   - Branch: `multiuser-platform`
   - Root Directory: `db_migrator`
   - Runtime: `Python 3`
   - Build Command: `python -m pip install --upgrade pip && python -m pip install -r requirements.txt`
   - Start Command: `python -m alembic upgrade head && python -m uvicorn web.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`
   - Health Check Path: `/health`

4. **Configure Staging Environment Variables** *(see [ENVIRONMENT_VARIABLES.md](ENVIRONMENT_VARIABLES.md))*:
   - `DATABASE_URL` = Internal Database URL of `dmv-staging-db`
   - `APP_ENV` = `staging`
   - `DEBUG` = `false`
   - `AUTH_REQUIRED` = `true`
   - `ALLOW_PRIVATE_DB_TARGETS` = `false`
   - `SECRET_KEY` = Generate a new 32+ byte random secret
   - `APP_BASE_URL` = `https://<your-staging-service>.onrender.com`
   - `OWNER_EMAIL` = Your staging test owner email
   - `SESSION_LIFETIME_HOURS` = `168`
   - `EMAIL_PROVIDER` = `resend` or `brevo` (staging-safe API key / test recipient)
   - `EMAIL_API_KEY` = Staging provider key
   - `EMAIL_FROM` = Verified sender address
   - `TRUSTED_HOSTS` = `<your-staging-service>.onrender.com`
   - `CORS_ORIGINS` = *(leave empty for same-origin only)*
   - `LOG_LEVEL` = `INFO`

---

## 3. Staging Database Migration & Verification

Alembic revisions applied in order:
1. `20261218_0001` — Initial platform tables (`users`, `sessions`, `auth_tokens`, `migration_history`, `activity_logs`, `audit_log`)
2. `20261218_0002` — Phase 5 structured activity/audit columns & composite indexes
3. `20261218_0003` — Phase 8 `created_by_app`, `error_summary`, and `extra_target_tables` on `migration_history`

Manual verification via Render Shell (on **staging** only):
```bash
python -m alembic current
python -m platform_db.database health
```
Confirm:
- `alembic current` reports `20261218_0003 (head)`.
- `GET https://<staging>.onrender.com/health` returns `{"status":"ok","platform_db":"connected"}`.
- Restart the staging service from Render Dashboard and confirm registered test accounts and migration history persist.

---

## 4. Staging End-to-End Acceptance Checklist

Run against the deployed staging HTTPS URL (baseline: [PHASE9_TEST_REPORT.md](PHASE9_TEST_REPORT.md)):
- [ ] `GET /health` returns `200` with `platform_db: "connected"`.
- [ ] Response headers include `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Content-Security-Policy`.
- [ ] Registration sends verification email over HTTPS API; verification link works once; reuse rejected.
- [ ] Login sets `HttpOnly; Secure; SameSite=Lax` cookie `dbm_session`; logout invalidates session.
- [ ] Password reset works end-to-end and revokes active sessions.
- [ ] `USER`, `ADMIN`, and `OWNER` roles enforce `/dashboard`, `/admin`, `/api/admin/*`, and `/api/owner/*`.
- [ ] User Dashboard displays Profile edit, Migration History, Validation Results, and Database Activity (zero cross-user leakage across 2+ real test accounts).
- [ ] Admin Dashboard displays live PostgreSQL Overview metrics, User Management, Migration Monitoring, Activity Logs, and `OWNER`-only Administrator Management.
- [ ] Mode 1, Mode 2, and Demo Mode (Mode 3) execute cleanly; Demo isolates concurrent sessions and cleans up on Reset.
- [ ] SSRF blocks `127.0.0.1`, `169.254.169.254`, `10.0.0.1`, `localhost`, and the staging `DATABASE_URL` endpoint.
- [ ] Restarting the staging service preserves PostgreSQL data and marks any stuck `RUNNING` job as `INTERRUPTED`.
- [ ] Zero secrets appear in Render startup logs.

Also execute the 13 live-PostgreSQL/Docker pytest suites against a reachable PostgreSQL test database (or staging-isolated test DB URL) before promoting to production.

---

## 5. Production Rollout Procedure *(Gated — Explicit Approval Required)*

Current production URL: `https://database-migration-validator.onrender.com` (observed running pre-Phase-2 single-user `main` `ae0b8df`; `/health` returns `404`, `/api/defaults` returns `200`).

**Prerequisites before merging to `main`**:
1. Provision a **persistent paid Render PostgreSQL 16 instance** for production (with automated backups enabled).
2. Create a manual snapshot/backup of any existing production files/data (`data/history.db` if present on persistent disk, though standard Render ephemeral disk does not persist local SQLite files across deploys).
3. Configure all **production** environment variables in Render Dashboard (`APP_ENV=production`, `DEBUG=false`, `AUTH_REQUIRED=true`, `ALLOW_PRIVATE_DB_TARGETS=false`, fresh `SECRET_KEY`, production `DATABASE_URL`, `APP_BASE_URL=https://database-migration-validator.onrender.com`, `OWNER_EMAIL`, real HTTPS `EMAIL_PROVIDER`/`EMAIL_API_KEY`/`EMAIL_FROM`, `TRUSTED_HOSTS=database-migration-validator.onrender.com`).
4. Verify staging acceptance checklist above is 100% green and obtain explicit approval.

**Rollout steps**:
1. Update existing production Render service settings (Root Directory `db_migrator`, build/start commands, health check path `/health`) while keeping existing deploy running until merge.
2. Merge `multiuser-platform` into `main` (`git checkout main && git merge --no-ff multiuser-platform`) and push `main` (only after explicit approval).
3. Monitor Render build logs, Alembic `20261218_0001 -> 0003` execution logs, and startup summary (verify secrets masked).
4. Verify `GET https://database-migration-validator.onrender.com/health` returns `{"status":"ok","platform_db":"connected"}`.
5. Register/verify the `OWNER_EMAIL` account and confirm `OWNER` role sync.
6. Run non-destructive post-deploy smoke tests (Demo Mode, User Dashboard, Admin Dashboard, SSRF block, logout, multi-user isolation).
7. If legacy `data/history.db` exists on disk, import cleanly via `OWNER`-only `POST /api/history/import-legacy`.

---

## 6. Rollback Strategy

1. **Application Rollback**: In Render Dashboard → Production Web Service → **Deploys**, redeploy the last known good pre-Phase-10 deploy (commit `ae0b8df`) immediately if startup or auth fails.
2. **Database Rollback**:
   - The new platform tables are completely separate from user migration targets and do not touch any external databases.
   - If a schema issue occurs, restore the Render PostgreSQL snapshot/backup taken before rollout, OR run `python -m alembic downgrade 20261218_0002` / `base` only after confirming no production user records need preservation.
3. **Config Rollback**: Keep previous env vars documented outside Git; never delete the prior working PostgreSQL backup until post-deploy verification passes.

---

## 7. Beta Tester Checklist & Invitation Draft

### Beta Tester Checklist
- [ ] Register using a real email address and complete email verification.
- [ ] Log in and test Demo Mode (Small preset → **Break the data** → **Validate only** → **Reset demo**).
- [ ] Open **My Dashboard** → verify Profile edit, Migration History, Validation Results, and Database Activity.
- [ ] Report bugs with steps to reproduce, timestamp, browser/viewport, and sanitized error text (never send DB passwords or private row data).
- [ ] Note known limitations: free Render cold starts (~15–30s), private/localhost DBs are intentionally blocked for SSRF protection, and non-PostgreSQL TLS pinned-IP certs may require IP SANs.

### Draft Beta Invitation *(Do NOT send automatically)*
> Subject: Beta Invite — Database Migration Validator (Multi-User Upgrade)
>
> Hi [Name],
>
> You're invited to test the new multi-user version of **Database Migration Validator** at `https://database-migration-validator.onrender.com`.
>
> **Getting Started**:
> 1. Click **Register**, create an account, and verify your email from the link we send you.
> 2. Try the built-in interactive demo anytime using **Try demo** in the top-right corner (no external database needed).
> 3. For your own databases, open Mode 1 or Mode 2 after logging in. Your runs, validation summaries, and activity history live privately in **My Dashboard**.
>
> **Privacy & Security**: We never store your database passwords, usernames, hostnames, ports, or table row data. Connections to localhost, private IP ranges, and cloud metadata addresses are blocked for security.
>
> **Feedback**: Please reply with any bugs or UX notes (include the approximate time and screenshot, without sharing credentials or sensitive data).
>
> Thanks for helping us test!
