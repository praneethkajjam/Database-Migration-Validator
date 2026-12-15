# Generic Database Migration Validator

**Quick start: run the app and click Start demo**

```bash
cd db_migrator
python -m pip install -r requirements.txt
python -m uvicorn web.main:app --reload --port 8000
```

Open `http://localhost:8000` and try **Mode 3: Interactive SQLite Demo** directly from the landing page — no external database, credentials, or Docker required.

### Mode 3: Try the demo (no database needed)

Choose a dataset size (**Small** default ~3,030 rows finishing in a few seconds, **Medium** ~15,000 rows, or **Large** 50,000+ rows) and click **Start demo**:

- **Guided steps & progress**: Tracks planned row counts and the current table across three checked steps (`1. Sample data created`, `2. Data copied to the target`, `3. Data checked`) while running and on the results dashboard.
- **Plain metric explanations & throughput**: Shows plain-English definitions below every dashboard card, migration time + rows/sec, and an explicit note on the intentionally failed table (`problematic_records`).
- **Break the data & Validate only**: Click **Break the data** to delete a few rows in 3 tables and alter 1 value inside `demo_data/demo_target.db` (without touching `demo_source.db`), then click **Validate only** to see changed tables marked **Partial** with row/value diffs and a **Before → After** metric comparison.
- **Check it manually**: Shows the full paths of `demo_data/demo_source.db` and `demo_data/demo_target.db` plus copyable SQLite verification queries for **DB Browser for SQLite**.
- **Reset demo**: Confirms and deletes the `demo_data/` SQLite files and demo results, returning to the demo start screen. Demo runs never save to Mode 1 History.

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

- `migration_demo_source` (**Create sample source database**): 10 sample tables (~2,440 rows, mixed types, foreign keys, `NULL`s, and one intentionally problematic table).
- `migration_demo_target` (**Create empty target database**): a fresh empty target database on the same server, or enable **Use a different server or database type for the target** to test cross-dialect migration (e.g. MySQL → PostgreSQL).

Existing databases are never dropped or modified without your confirmation. The **Your test databases** panel shows live table row counts, and **Clean up demo databases** removes only the `migration_demo_source` and `migration_demo_target` databases created by this app.

### How to verify manually

After any migration (Modes 1, 2, or 3), scroll to the **Check it manually** panel on the dashboard:

- View the exact source and target database names, server host/port, and full file paths for SQLite files (including `demo_data/` files in Mode 3).
- Follow the tailored client instructions (**DB Browser for SQLite**, **MySQL Workbench**, **pgAdmin**, **SSMS**, **Oracle SQL Developer**, or **DBeaver**).
- Copy or download ready-to-run verification queries (**Download SQL script** -> `verify_migration.sql`) to list tables, check `SELECT COUNT(*)` per table, and inspect sample rows (`SELECT * ... LIMIT 10`).
- Use **Download sample data script** (`sample_data.sql`) to inspect or manually import the seed schema and rows.

A pluggable Python + SQLAlchemy 2.x database migration and validation framework with a FastAPI + HTML/JS dashboard.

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

Copy `.env.example` to `.env` and fill in your source/target database credentials (never hardcode credentials in code):

```bash
cp .env.example .env
```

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
