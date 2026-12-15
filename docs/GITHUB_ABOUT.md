# GitHub Repository Metadata (`About`)

## About (under 160 characters)

Migrate schemas & data across MySQL, PostgreSQL, SQL Server, Oracle & SQLite with a per-table validation dashboard and one-click demo.

*(Length: 134 characters)*

## Website

`https://your-demo-url.example.com` *(placeholder — replace if hosted)*

## Topics

```text
database-migration, data-validation, fastapi, sqlalchemy, mysql, postgresql, sqlite, python, etl
```

## Resume / Portfolio Summary (2 sentences)

Built a cross-dialect database migration and validation web application in Python, FastAPI, and SQLAlchemy 2.x supporting MySQL, PostgreSQL, SQL Server, Oracle, and SQLite with foreign-key topological ordering, batch transfer, and automatic per-table verification (row counts, column aggregates, and sampled row checks). Added safe same-server collision detection, Mode 1 local SQLite run history with run comparison, and a zero-setup interactive SQLite demo with live data-tampering and recovery checks.

## College Project Report Summary (5 lines)

1. **Problem & Goal**: Migrating tables between different SQL engines often introduces silent schema mismatches, missing rows, or corrupted values that manual spot-checks miss.
2. **Architecture**: Designed a pluggable `DatabaseAdapter` layer over SQLAlchemy 2.x with a neutral type mapper supporting MySQL/MariaDB, PostgreSQL, SQL Server, Oracle, and SQLite.
3. **Migration & Validation Engine**: Transfers tables in topological foreign-key order with batching and retry support, then verifies schema structure, NULL/MIN/MAX/SUM/hash aggregates, and sampled rows per table.
4. **Web Interface & Guided Demo**: Built a FastAPI + HTML/JS + Chart.js dashboard featuring a one-click SQLite demo (`Small`, `Medium`, `Large` presets, `"Break the data"`, `"Validate only"`), same-server safety checks, and manual SQL export.
5. **Run History & Testing**: Implemented a local SQLite run-history store (`data/history.db`, secret-free) with multi-run comparison charts, backed by automated `pytest` unit and FastAPI integration suites.
