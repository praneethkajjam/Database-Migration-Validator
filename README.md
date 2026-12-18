# Generic Database Migration Validator

Generic Database Migration Validator is a web-based tool that copies schemas and table rows from any supported SQL database (MySQL/MariaDB, PostgreSQL, SQL Server, Oracle, or SQLite) to any other supported SQL dialect and automatically checks every migrated table for integrity. Built for data engineers, DBAs, and backend developers migrating or auditing databases, it pairs foreign-key-ordered batch copying with a clear per-table pass/partial/fail dashboard showing row counts, column aggregates, and sample-row mismatches. Unlike CLI-only dump tools, it includes a one-click interactive SQLite demo—complete with dataset size presets and a live **Break the data** integrity test—so anyone can explore the full workflow without installing databases or entering credentials.

## Features

- Cross-dialect schema and data migration across MySQL/MariaDB, PostgreSQL, SQL Server, Oracle, and SQLite
- Per-table validation dashboard with row counts, column aggregates, sample checks, and Chart.js visualizations
- Interactive **Try demo** mode with Small/Medium/Large presets, **Break the data**, and **Check it manually** SQL scripts
- Local Mode 1 run history and comparison (without storing credentials)
- Light and dark mode (follows system preference on first visit and remembers your choice in the header toggle)

## Quick start: run the app and click Try demo in the top right

```bash
cd db_migrator
python -m pip install -r requirements.txt
python -m uvicorn web.main:app --port 8000
```

Open `http://localhost:8000` and click **Try demo** in the top right — no external database, credentials, or Docker required. You can choose between your own database (Mode 1) or creating sample tables on your server (Mode 2) on the landing page, or launch the interactive SQLite demo anytime from the persistent header bar.

### Preview

![Landing page setup options](docs/screenshots/01-landing.png)
*Choose between Mode 1 (your own databases) or Mode 2 (generate sample databases on your server), or click Try demo in the top right.*

![Demo results dashboard](docs/screenshots/03-demo-results.png)
*Per-table pass/partial/fail validation dashboard showing metric cards, Chart.js graphs, and diagnostics.*

![Break the data and Validate only comparison](docs/screenshots/04-break-data.png)
*Using "Break the data" + "Validate only" catches missing rows and modified values with a Before → After comparison.*

### Demo (Mode 3 — separate option in the header)

Click **Try demo** in the top-right header bar to run the interactive SQLite demo directly (and click **Exit demo** in the header whenever you want to return to the setup screen). Inside Demo mode you can also switch dataset sizes (**Small (Default · 3,030)**, **Medium (~15k rows · 14,990 rows)**, or **Large (50,000+ rows · 51,175 rows)**) and click **Run selected size**:

- **Guided steps & progress**: Tracks planned row counts and the current table across three checked steps (`1. Sample data created`, `2. Data copied to the target`, `3. Data checked`) while running and on the results dashboard.
- **Plain metric explanations & throughput**: Shows plain-English definitions below every dashboard card (`Correct`, `Partial`, `Failed`, `Success %`), migration time + rows/sec, and an explicit note (`"This table was made to fail on purpose so you can see how errors are reported."`) on `problematic_records`.
- **Break the data & Validate only**: Click **Break the data** to delete rows in 3 tables (`activity_logs`, `assignments`, `special_chars_notes`) and alter 1 `salary` value in `employees` inside `demo_data/demo_target.db` (never modifying `demo_source.db`), then click **Validate only** to see changed tables marked **Partially transferred** with row/value diffs and a **Before → After Comparison** strip.
- **Check it manually**: Shows the full paths of `demo_data/demo_source.db` and `demo_data/demo_target.db` plus copyable SQLite verification queries for **DB Browser for SQLite**.
- **Reset demo**: Confirms and deletes the `demo_data/` SQLite files (`demo_source.db`, `demo_target.db`, `demo_migration_results.json`) and demo results, returning to the demo start screen. Demo runs never save to Mode 1 History.

### Mode 1: I have my own database

Choose **I have my own database** on the landing page. All fields start empty with no demo defaults (`Select database type` placeholder; only the default port is filled after picking a database type). Enter your existing source and target details (`sqlite`, `mysql`, `postgres`, `mssql`, or `oracle` Service name), test each connection, choose tables, and click either action:

- **Optional target database name**: Leave the target database name (or SQLite file path) empty to automatically create a target named after the source database (for SQLite, `<source_name>.db` inside `data/` or your chosen folder). If the target is missing on the server, the app previews the target name and asks before creating it.
- **Safe same-server handling**: Same-server detection compares normalized hosts/IPs, ports, instances, and server fingerprints regardless of credentials. Same-server + same-database migrations are blocked; when target name is omitted on the same server, it auto-suggests `<source_name>_migrated` so source data is never overwritten. Existing target databases and tables prompt whether to skip or replace.
- **Migrate and Validate**: Copies selected tables from source to target, then automatically validates them and opens the results dashboard.
- **Validate only (no changes)**: Read-only check of existing source and target tables without writing anything (use this to check data that was already migrated, by this app or by another tool).

Credentials stay in session memory only.

### History (Mode 1 only)

Every Mode 1 run (**Migrate and Validate**, **Validate only**, and **Retry Failed**) is recorded locally in `data/history.db` (ignored by git) via `SQLiteHistoryAdapter` — usernames, passwords, connection strings with secrets, and table row data are never saved.

- Open the **History** tab (visible only in Mode 1) to filter past runs by run type, database name, status, or date range.
- Click any run to open its full saved results view, download CSV/JSON reports, delete individual runs, or **Clear all history**.
- Use **Compare two runs** to inspect table-level status changes and success % trends between two runs of the same source and target, or **Re-run with same settings** (which restores database settings while leaving username and password empty).

### Mode 2: I have a database server but no data

Choose **I have a database server but no data** to log into your database server and create **both**:

- `migration_demo_source` (**Create sample source database**): 10 sample tables (2,445 rows, mixed types, foreign keys, `NULL`s, large text/BLOBs, reserved-word column names, and one intentionally problematic table `problematic_records`).
- `migration_demo_target` (**Create empty target database**): a fresh empty target database on the same server, or enable **Use a different server or database type for the target** to test cross-dialect migration (e.g. MySQL → PostgreSQL).

Existing databases are never dropped or modified without your confirmation. The **Your test databases** panel shows live table row counts, and **Clean up demo databases** removes only the `migration_demo_source` and `migration_demo_target` databases created by this app.

### How to verify manually

After any migration (Modes 1, 2, or 3), scroll to the **Check it manually** panel on the dashboard:

- View the exact source and target database names, server host/port, and full file paths for SQLite files (including `demo_data/` files in Mode 3).
- Follow the tailored client instructions (**DB Browser for SQLite**, **MySQL Workbench**, **pgAdmin**, **SSMS**, **Oracle SQL Developer**, or **DBeaver**).
- Copy or download ready-to-run verification queries (**Download SQL script** -> `verify_migration.sql`) to list tables, check `SELECT COUNT(*)` per table, and inspect sample rows (`SELECT * ... LIMIT 10`).
- Use **Download sample data script** (`sample_data.sql`) to inspect or manually import the seed schema and rows.

## Screenshots

> Note: Screenshots should be taken in both light and dark themes.

![Interactive Demo Walkthrough](docs/screenshots/demo.gif)
*End-to-end Demo walkthrough: Try demo → View results → Break the data → Validate only.*

1. **Landing page (`01-landing.png`)**
   ![Landing page with two setup cards and Try demo in header](docs/screenshots/01-landing.png)
   *Choose Mode 1 (connect your own databases) or Mode 2 (seed a test server), or click Try demo in the top-right header.*

2. **Demo in progress (`02-demo-running.png`)**
   ![Demo migration in progress](docs/screenshots/02-demo-running.png)
   *Live 3-step guided checklist, planned row count badge, current table pill, and progress bar.*

3. **Demo results dashboard (`03-demo-results.png`)**
   ![Demo results dashboard](docs/screenshots/03-demo-results.png)
   *Dashboard showing 10 tables (8 Correct, 1 Partial, 1 intentional Fail), plain card explanations, throughput, charts, and diagnostics.*

4. **After "Break the data" & "Validate only" (`04-break-data.png`)**
   ![Dashboard after Break the data and Validate only](docs/screenshots/04-break-data.png)
   *Before → After metric comparison strip and partial table diagnostics highlighting row-count and sample-value mismatches.*

5. **"Check it manually" panel (`05-check-manually.png`)**
   ![Check it manually SQL verification panel](docs/screenshots/05-check-manually.png)
   *Copyable verification SQL, DB Browser for SQLite file paths, and downloadable SQL scripts.*

6. **Mode 1 connection form (`06-mode1-form.png`)**
   ![Empty Mode 1 connection form](docs/screenshots/06-mode1-form.png)
   *Mode 1 starts empty with no demo defaults (`Select database type`) and includes the Mode 1-only `Results | History` tabs.*

7. **Mode 2 server setup (`07-mode2.png`)**
   ![Mode 2 server sample-database setup](docs/screenshots/07-mode2.png)
   *Mode 2 login screen for provisioning `migration_demo_source` and `migration_demo_target` on your own database server.*

## Supported Databases

- **MySQL / MariaDB** (`pymysql`)
- **PostgreSQL** (`psycopg2-binary`)
- **Microsoft SQL Server** (`pymssql` or `pyodbc`)
- **Oracle** (`oracledb`)
- **SQLite** (built-in)

Adding a new database requires implementing one subclass of `DatabaseAdapter` in `adapters/` and registering it in `adapters/__init__.py`.

## Project Structure

```text
db_migrator/
├── docker-compose.yml        # MySQL 8, PostgreSQL 16, SQL Server 2022 containers
├── .env.example              # Credentials & connection template
├── requirements.txt          # Python dependencies
├── README.md
├── adapters/
│   ├── __init__.py           # Adapter registry & factory
│   ├── base.py               # Abstract DatabaseAdapter + shared SQLAlchemyBaseAdapter
│   ├── mysql_adapter.py
│   ├── postgres_adapter.py
│   ├── mssql_adapter.py
│   ├── oracle_adapter.py
│   └── sqlite_adapter.py
├── type_mapper.py            # Neutral intermediate type system
├── migrate.py                # MigrationEngine (FK order, batch copy, retry, logging)
├── validate.py               # MigrationValidator (counts, schema, aggregates, 100-row sample)
├── seed_data.py              # Sample 9-table source DB generator with edge cases
├── docs/
│   ├── GITHUB_ABOUT.md       # Repository About, topics, resume, and report summaries
│   └── screenshots/          # Demo and UI screenshots + walkthrough GIF
├── web/
│   ├── main.py               # FastAPI backend
│   ├── history_store.py      # SQLite adapter for Mode 1 run history
│   ├── sample_data.py        # Cross-dialect sample database & demo provisioner
│   └── static/               # Vanilla HTML/CSS/JS + Chart.js dashboard
└── tests/
    ├── test_migration.py     # Pytest suite (unit + SQLite E2E + MySQL/Postgres/MSSQL pairs)
    └── test_web_api.py       # Pytest suite for FastAPI endpoints, Demo, Mode 1, and Mode 2
```

## Setup & Quickstart

### 1. Install dependencies

```bash
cd db_migrator
python -m pip install -r requirements.txt
```

### 2. Configure environment variables

Copy `.env.example` to `.env` and fill in your settings (never hardcode credentials or commit `.env`):

```bash
cp .env.example .env
```

Key platform environment variables (see `.env.example` for placeholders):
- `DATABASE_URL`: Optional PostgreSQL URL (`postgres://` / `postgresql://` normalized to `postgresql+psycopg2://`); local Docker `platform_db` runs on port `5433`.
- `APP_ENV`: `local` (default), `staging`, or `production`.
- `APP_BASE_URL`: Public base URL used in verification and password-reset links (default `http://localhost:8000`).
- `AUTH_REQUIRED`: Defaults to `false` in `local` and `true` in `staging`/`production` (blocks Mode 1 & Mode 2 when logged out while keeping Demo public).
- `SECRET_KEY`, `OWNER_EMAIL` (grants `OWNER` role exclusively to the matching verified account on startup/verification/login or via `python -m auth.rbac init-owner`), `SESSION_LIFETIME_HOURS` (`168` default).
- `EMAIL_PROVIDER` (`console` allowed in `local` only; `brevo` or `resend` HTTPS APIs for `staging`/`production`), `EMAIL_API_KEY`, `EMAIL_FROM`.

### 3. Start local test databases (optional, requires Docker)

```bash
docker compose up -d
```

### 4. Seed sample source data

```bash
python seed_data.py
```

This creates 9 tables including foreign keys, empty tables, `NULL` values, special characters/Unicode, large text/BLOBs, reserved-word identifiers (`order`, `select`, `group`, `user`), and an intentionally problematic table (`problematic_records`).

### 5. Launch the FastAPI dashboard

```bash
python -m uvicorn web.main:app --reload --port 8000
```

Open `http://localhost:8000` in your browser.

### 6. Run tests

```bash
pytest -v
```

> Note: Live cross-database pair tests (`MySQL -> Postgres`, `Postgres -> SQL Server`, `SQLite -> MySQL`) automatically run when the corresponding Docker containers are reachable and skip cleanly otherwise.

## Branches

- **`main`**: Primary branch running the FastAPI + HTML/JS dashboard (includes the `test1` merge; legacy Streamlit UI files were removed).
- **`demotest`**: Feature branch for Demo (Mode 3) enhancements (guided 3-step checklist, dataset size selector, Break the data simulation, Reset demo, and tests).
