# Environment Variable Reference

> **Security**: Never commit real secret values, API keys, passwords, or database URLs to Git. Configure staging and production values exclusively in the Render Dashboard.

| Variable | Default | Required In | Description |
|---|---|---|---|
| `DATABASE_URL` | *(unset)* | `staging`, `production` | PostgreSQL connection URL for the **platform** database (`postgres://` and `postgresql://` are normalized to `postgresql+psycopg2://`). Must be completely separate between staging and production. |
| `APP_ENV` | `local` | All | Runtime environment: `local`, `staging`, or `production`. Controls `AUTH_REQUIRED` default, HTTPS `Secure` cookies, `Strict-Transport-Security`, `DEBUG` enforcement, `EMAIL_PROVIDER=console` block, and SSRF opt-in lock. |
| `APP_BASE_URL` | `http://localhost:8000` | `staging`, `production` | Public HTTPS base URL used in verification, password-reset, and email-change links (no trailing slash). |
| `AUTH_REQUIRED` | `false` (`local`), `true` (`staging`/`production`) | Optional override | Forces authenticated, verified accounts for Mode 1 and Mode 2 while keeping Landing and Demo (Mode 3) public. Startup fails if `true` without `DATABASE_URL`. |
| `SECRET_KEY` | *(ephemeral fallback in local only)* | `staging`, `production` | Long random secret used for CSRF/HMAC signing (use Render `generateValue: true` or `openssl rand -hex 32`). Separate value per environment. |
| `OWNER_EMAIL` | *(unset)* | `staging`, `production` | Email address granted the single exclusive `OWNER` role after email verification (re-synced on startup, verification, login, and `python -m auth.rbac init-owner`). |
| `SESSION_LIFETIME_HOURS` | `168` (7 days) | Optional | Sliding session cookie lifetime in hours. |
| `EMAIL_PROVIDER` | *(unset)* | `staging`, `production` | Transactional HTTPS email provider: `brevo` or `resend`. (`console` is allowed **only** when `APP_ENV=local`; SMTP is never used because Render free plans block SMTP ports.) |
| `EMAIL_API_KEY` | *(unset)* | `staging`, `production` | API key for the chosen HTTPS email provider. Separate key or safe test sender in staging to avoid emailing real users. |
| `EMAIL_FROM` | *(unset)* | `staging`, `production` | Verified sender email address for outbound transactional emails. |
| `DEBUG` | `false` | Optional | Debug flag. Forced to `false` in `production`; startup refuses to boot if `DEBUG=true` when `APP_ENV=production`. |
| `TRUSTED_HOSTS` | *(empty = permissive)* | Recommended in `staging`/`production` | Comma-separated hostnames allowed by `TrustedHostMiddleware` (e.g., `db-migration-validator-staging.onrender.com`). |
| `CORS_ORIGINS` | *(empty = same-origin only)* | Optional | Comma-separated explicit origins for `CORSMiddleware`. Wildcard `*` is rejected in `staging` and `production`. |
| `ALLOW_PRIVATE_DB_TARGETS` | `false` | Local Docker tests only | Opt-in allowance for private/loopback DB migration targets. **Always ignored** (forced `false`) when `APP_ENV` is `staging` or `production`. Platform DB (`DATABASE_URL`) is blocked unconditionally. |
| `DEMO_WORKSPACES_ROOT` | *(system temp `dmv_demo_workspaces`)* | Optional | Override base directory for cryptographically isolated per-session Mode 3 demo SQLite workspaces (never inside `web/static/`). |
| `MIGRATION_BATCH_SIZE` | `1000` | Optional | Default batch size returned by `/api/defaults`. |
| `LOG_LEVEL` | `INFO` | Optional | Python logging level (`INFO`, `WARNING`, `ERROR`). Secrets are masked in startup summaries and sanitized in audit logs. |

## Verification Rules
- Startup logs emit only masked summaries via `safe_startup_summary()` (`DATABASE_URL`, `SECRET_KEY`, and `EMAIL_API_KEY` never appear).
- Cookies (`dbm_session`, `dbm_csrf`, `dmv_ws`) automatically set `Secure=True`, `HttpOnly`, and `SameSite=Lax` whenever `APP_ENV != "local"`, and `Strict-Transport-Security` is added on all HTTPS responses.
