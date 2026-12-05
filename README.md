# Generic Database Migration Validator

**Quick start: run the app and click Start demo**

```bash
cd db_migrator
python -m pip install -r requirements.txt
python -m uvicorn web.main:app --reload --port 8000
```

Open `http://localhost:8000` and click **Start demo** — no external database, credentials, or Docker required. The demo seeds a sample SQLite database in `demo_data/`, migrates it, and displays correct, partial, and failed validation results in about 30 seconds.

### Mode 1: I have my own database

Choose **I have my own database** on the landing page to enter connection details for your existing source and target databases (`sqlite`, `mysql`, `postgres`, `mssql`, or `oracle` Service name), test each connection, pick which tables to migrate, and view the validation dashboard. Credentials stay in session memory only.

### Mode 2: I have a database server but no data

Choose **I have a database server but no data** to log into your own database server, safely create a new sample database (default `migration_demo_source`, asking before replacing if it already exists), and migrate it to any target. Use **Clean up demo databases** when finished to remove only the demo databases created by the app.

A pluggable Python + SQLAlchemy 2.x database migration and validation framework with both a FastAPI + HTML/JS UI and a Streamlit + Plotly dashboard.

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
├── app.py                    # Streamlit dashboard
├── web/
│   ├── main.py               # FastAPI backend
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

### 5. Launch a dashboard (Two UIs)

This project provides **two interchangeable UIs** built on top of the same migration and validation engine:

1. **Streamlit + Plotly UI (port 8501)**

   ```bash
   python -m streamlit run app.py
   ```

   Open `http://localhost:8501` in your browser.

2. **FastAPI + HTML/JS + Chart.js UI (port 8000)**

   ```bash
   python -m uvicorn web.main:app --reload --port 8000
   ```

   Open `http://localhost:8000` in your browser.

### 6. Run tests

```bash
pytest -v
```

> Note: Live cross-database pair tests (`MySQL -> Postgres`, `Postgres -> SQL Server`, `SQLite -> MySQL`) automatically run when the corresponding Docker containers are reachable and skip cleanly otherwise.
