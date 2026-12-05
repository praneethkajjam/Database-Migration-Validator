"""Rich cross-dialect sample database generator for Demo and Mode 2."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    create_engine,
    text,
)
from sqlalchemy.engine import URL

from adapters import get_adapter
from adapters.base import ConnectionConfig

logger = logging.getLogger(__name__)

DEMO_DIR_NAME = "demo_data"
DEFAULT_SAMPLE_DB_NAME = "migration_demo_source"
DEMO_FAILED_EXPLANATION = (
    "This table was made to fail on purpose so you can see how errors are reported."
)
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def _chunked_insert(conn: Any, table: Table, rows: list[dict[str, Any]], chunk_size: int = 200) -> None:
    """Insert rows in small batches to respect parameter limits across all dialects."""
    for start in range(0, len(rows), chunk_size):
        conn.execute(table.insert(), rows[start : start + chunk_size])


def seed_rich_sample_database(
    config: ConnectionConfig,
    include_demo_anomalies: bool = False,
) -> list[str]:
    """Populate a database with 9+ tables (2,400+ rows) compatible with every supported dialect.

    When ``include_demo_anomalies`` is True (SQLite demo mode), also creates
    ``partial_sync_records`` and ``problematic_records`` so the validation dashboard
    demonstrates correct, partial, and failed outcomes together.
    """
    adapter = get_adapter(config)
    adapter.connect()
    try:
        engine = adapter.engine
        assert engine is not None
        metadata = MetaData()

        departments = Table(
            "departments",
            metadata,
            Column("dept_id", Integer, primary_key=True),
            Column("dept_name", String(100), nullable=False),
            Column("is_active", Boolean, nullable=False),
        )

        employees = Table(
            "employees",
            metadata,
            Column("emp_id", Integer, primary_key=True),
            Column("dept_id", Integer, ForeignKey("departments.dept_id"), nullable=True),
            Column("full_name", String(150), nullable=False),
            Column("email", String(150), nullable=True),
            Column("salary", Numeric(12, 2), nullable=True),
            Column("hire_date", Date, nullable=False),
            Column("is_remote", Boolean, nullable=False),
        )

        projects = Table(
            "projects",
            metadata,
            Column("project_id", Integer, primary_key=True),
            Column("title", String(120), nullable=False),
            Column("budget", Float, nullable=False),
            Column("created_at", DateTime, nullable=False),
        )

        assignments = Table(
            "assignments",
            metadata,
            Column("emp_id", Integer, ForeignKey("employees.emp_id"), primary_key=True),
            Column("project_id", Integer, ForeignKey("projects.project_id"), primary_key=True),
            Column("hours_allocated", Integer, nullable=False),
        )

        activity_logs = Table(
            "activity_logs",
            metadata,
            Column("log_id", Integer, primary_key=True),
            Column("emp_id", Integer, ForeignKey("employees.emp_id"), nullable=True),
            Column("action", String(80), nullable=False),
            Column("details", Text, nullable=True),
            Column("logged_at", DateTime, nullable=False),
        )

        empty_audit_log = Table(
            "empty_audit_log",
            metadata,
            Column("log_id", Integer, primary_key=True),
            Column("event_name", String(100), nullable=False),
            Column("logged_at", DateTime, nullable=False),
        )

        special_chars_notes = Table(
            "special_chars_notes",
            metadata,
            Column("note_id", Integer, primary_key=True),
            Column("author", String(80), nullable=False),
            Column("content", Text, nullable=True),
        )

        if not include_demo_anomalies:
            large_blobs = Table(
                "large_blobs",
                metadata,
                Column("blob_id", Integer, primary_key=True),
                Column("label", String(80), nullable=False),
                Column("long_text", Text, nullable=False),
                Column("payload", LargeBinary, nullable=False),
            )
        else:
            large_blobs = None

        reserved_order = Table(
            "order",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("select", String(60), nullable=False),
            Column("group", String(60), nullable=True),
            Column("user", String(60), nullable=False),
        )

        for tbl in reversed(metadata.sorted_tables):
            tbl.drop(engine, checkfirst=True)
        for extra_tbl in ("partial_sync_records", "problematic_records"):
            if adapter.table_exists(extra_tbl):
                adapter.drop_table(extra_tbl)

        metadata.create_all(engine)

        dept_names = [
            "Engineering",
            "Data Science",
            "Operations",
            "Platform",
            "Security",
            "Product",
            "Design",
            "Finance",
            "Support",
            "Research",
        ]
        dept_rows = [
            {"dept_id": i + 1, "dept_name": name, "is_active": i % 4 != 3}
            for i, name in enumerate(dept_names)
        ]

        base_hire = date(2020, 1, 15)
        emp_rows = [
            {
                "emp_id": i,
                "dept_id": None if i % 25 == 0 else ((i - 1) % len(dept_names)) + 1,
                "full_name": f"Employee {i:04d}",
                "email": None if i % 10 == 0 else f"emp{i:04d}@example.com",
                "salary": None if i % 20 == 0 else Decimal(f"{65000 + (i % 50) * 1250}.50"),
                "hire_date": base_hire + timedelta(days=(i * 3) % 1400),
                "is_remote": i % 2 == 0,
            }
            for i in range(1, 501)
        ]

        base_dt = datetime(2024, 1, 1, 9, 0, 0)
        proj_rows = [
            {
                "project_id": i,
                "title": f"Migration Initiative #{i:02d}",
                "budget": round(50000.25 + i * 3750.5, 2),
                "created_at": base_dt + timedelta(days=i * 5, minutes=i * 7),
            }
            for i in range(1, 61)
        ]

        # Ensure unique composite PK pairs
        seen_pairs: set[tuple[int, int]] = set()
        assign_rows: list[dict[str, Any]] = []
        for emp_id in range(1, 501):
            for offset in (0, 1):
                proj_id = ((emp_id + offset * 17) % 60) + 1
                if (emp_id, proj_id) not in seen_pairs:
                    seen_pairs.add((emp_id, proj_id))
                    assign_rows.append(
                        {
                            "emp_id": emp_id,
                            "project_id": proj_id,
                            "hours_allocated": 10 + ((emp_id + offset) % 35),
                        }
                    )

        log_actions = ["LOGIN", "EXPORT", "SYNC", "REVIEW", "APPROVE"]
        log_rows = [
            {
                "log_id": i,
                "emp_id": None if i % 40 == 0 else ((i - 1) % 500) + 1,
                "action": log_actions[i % len(log_actions)],
                "details": None if i % 15 == 0 else f"Automated event payload #{i}",
                "logged_at": base_dt + timedelta(hours=i),
            }
            for i in range(1, 801)
        ]

        special_rows = [
            {
                "note_id": 1,
                "author": "José García",
                "content": "Line 1: 'single quotes' & \"double quotes\"\nLine 2: Unicode & café",
            },
            {
                "note_id": 2,
                "author": "Müller",
                "content": "Semi;colons, tabs\tand\nnewlines",
            },
            {
                "note_id": 3,
                "author": "NullNote",
                "content": None,
            },
        ] + [
            {
                "note_id": i,
                "author": f"Author_{i}",
                "content": None if i % 5 == 0 else f"Note #{i} — αβγ / café / 'quoted'",
            }
            for i in range(4, 31)
        ]

        blob_rows = [
            {
                "blob_id": i,
                "label": f"large_payload_{i}",
                "long_text": ("A" if i % 2 == 0 else "XYZ-") * (1200 if i % 2 == 0 else 400),
                "payload": (b"\x00\x01\x02\xff\xfe\xfd" * 200) if i % 2 == 1 else (bytes(range(256)) * 5),
            }
            for i in range(1, 16)
        ]

        order_rows = [
            {
                "id": i,
                "select": "priority" if i % 2 == 1 else "standard",
                "group": None if i % 4 == 0 else f"group_{i % 3}",
                "user": f"user_{i}",
            }
            for i in range(1, 26)
        ]

        with engine.begin() as conn:
            _chunked_insert(conn, departments, dept_rows)
            _chunked_insert(conn, employees, emp_rows)
            _chunked_insert(conn, projects, proj_rows)
            _chunked_insert(conn, assignments, assign_rows)
            _chunked_insert(conn, activity_logs, log_rows)
            _chunked_insert(conn, special_chars_notes, special_rows)
            if large_blobs is not None:
                _chunked_insert(conn, large_blobs, blob_rows)
            _chunked_insert(conn, reserved_order, order_rows)

        created_tables = [t.name for t in metadata.tables.values()]

        if include_demo_anomalies:
            # 1) Partial-transfer demo table: first batch (rows 1..500) succeeds,
            #    row 560 in batch 2 has an invalid date so 500/600 rows transfer -> PARTIAL.
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE TABLE partial_sync_records ("
                        "id INTEGER PRIMARY KEY, "
                        "recorded_date DATE NOT NULL, "
                        "metric_value INTEGER NOT NULL, "
                        "note TEXT)"
                    )
                )
                partial_rows = []
                for idx in range(1, 601):
                    rec_date = "INVALID_DATE" if idx == 560 else (base_hire + timedelta(days=idx % 365)).isoformat()
                    partial_rows.append(
                        {
                            "id": idx,
                            "recorded_date": rec_date,
                            "metric_value": idx * 10,
                            "note": None if idx % 10 == 0 else f"Batch metric {idx}",
                        }
                    )
                for start in range(0, len(partial_rows), 200):
                    conn.execute(
                        text(
                            "INSERT INTO partial_sync_records (id, recorded_date, metric_value, note) "
                            "VALUES (:id, :recorded_date, :metric_value, :note)"
                        ),
                        partial_rows[start : start + 200],
                    )
            created_tables.append("partial_sync_records")

            # 2) Intentionally failing demo table: corrupt value in batch 1 -> 0 rows transferred -> FAILED.
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE TABLE problematic_records ("
                        "id INTEGER PRIMARY KEY, "
                        "amount NUMERIC, "
                        "description TEXT)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO problematic_records (id, amount, description) VALUES "
                        "(1, 100.50, 'valid row'), "
                        "(2, 'INVALID_NUMBER', 'intentionally corrupt numeric value'), "
                        "(3, 250.75, 'valid row 3'), "
                        "(4, 410.00, 'valid row 4'), "
                        "(5, 99.95, 'valid row 5')"
                    )
                )
            created_tables.append("problematic_records")

        logger.info("Seeded %d tables into %s", len(created_tables), config.db_type)
        return created_tables
    finally:
        adapter.disconnect()


def reset_demo_directory(demo_dir: Path | None = None) -> Path:
    """Delete existing demo SQLite files in demo_data/ and ensure the folder exists."""
    target_dir = demo_dir or Path(DEMO_DIR_NAME)
    target_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("demo_source.db", "demo_target.db", "demo_migration_results.json"):
        fpath = target_dir / fname
        if fpath.exists():
            fpath.unlink()
    return target_dir


def create_demo_databases(
    demo_dir: Path | None = None,
) -> tuple[ConnectionConfig, ConnectionConfig, list[str]]:
    """Recreate demo_data/demo_source.db and return (source_cfg, target_cfg, seeded_tables)."""
    target_dir = reset_demo_directory(demo_dir)
    src_path = target_dir / "demo_source.db"
    tgt_path = target_dir / "demo_target.db"

    src_cfg = ConnectionConfig(db_type="sqlite", database=str(src_path))
    tgt_cfg = ConnectionConfig(db_type="sqlite", database=str(tgt_path))
    tables = seed_rich_sample_database(src_cfg, include_demo_anomalies=True)
    return src_cfg, tgt_cfg, tables


# ---------------------------------------------------------------------------
# Mode 2: Server database provisioning & safe cleanup
# ---------------------------------------------------------------------------


def validate_database_name(db_type: str, db_name: str) -> str:
    """Validate and normalize the requested sample database name or SQLite path."""
    cleaned = (db_name or "").strip() or DEFAULT_SAMPLE_DB_NAME
    dialect = db_type.strip().lower()
    if dialect == "sqlite":
        if not cleaned.lower().endswith(".db") and not cleaned.lower().endswith(".sqlite"):
            cleaned = f"{cleaned}.db"
        return cleaned
    if not _SAFE_IDENT_RE.match(cleaned):
        raise ValueError(
            "Database name must start with a letter or underscore and contain only "
            "letters, numbers, and underscores (max 63 chars)."
        )
    return cleaned


def is_permission_error(exc: Exception) -> bool:
    """Heuristically detect insufficient-privilege errors across SQL dialects."""
    msg = str(exc).lower()
    markers = (
        "permission denied",
        "access denied",
        "insufficient privilege",
        "insufficient privileges",
        "must be owner",
        "not authorized",
        "ora-01031",
        "1044",
        "1045",
        "42501",
        "permission was denied",
    )
    return any(m in msg for m in markers)


def _sanitize_msg(text_val: str, *secrets: str) -> str:
    cleaned = text_val
    for s in secrets:
        if s:
            cleaned = cleaned.replace(s, "***")
    return cleaned


def _admin_engine(server_cfg: ConnectionConfig):
    """Build a server-level SQLAlchemy engine (AUTOCOMMIT) without requiring the target DB."""
    dialect = server_cfg.db_type.strip().lower()
    if dialect in {"mysql", "mariadb"}:
        url = URL.create(
            drivername="mysql+pymysql",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=server_cfg.host or "localhost",
            port=server_cfg.port or 3306,
            database=None,
            query={"charset": "utf8mb4"},
        )
        return create_engine(url, isolation_level="AUTOCOMMIT", future=True)

    if dialect in {"postgres", "postgresql"}:
        url = URL.create(
            drivername="postgresql+psycopg2",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=server_cfg.host or "localhost",
            port=server_cfg.port or 5432,
            database=server_cfg.database or "postgres",
        )
        return create_engine(url, isolation_level="AUTOCOMMIT", future=True)

    if dialect in {"mssql", "sqlserver"}:
        url = URL.create(
            drivername="mssql+pymssql",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=server_cfg.host or "localhost",
            port=server_cfg.port or 1433,
            database="master",
        )
        return create_engine(url, isolation_level="AUTOCOMMIT", future=True)

    if dialect == "oracle":
        service_name = server_cfg.extra.get("service_name") or server_cfg.database
        query = {"service_name": service_name} if service_name else {}
        url = URL.create(
            drivername="oracle+oracledb",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=server_cfg.host or "localhost",
            port=server_cfg.port or 1521,
            query=query,
        )
        return create_engine(url, future=True)

    raise ValueError(f"Unsupported database type for provisioning: {server_cfg.db_type}")


def _database_exists(conn: Any, dialect: str, db_name: str) -> bool:
    if dialect in {"mysql", "mariadb"}:
        row = conn.execute(
            text(
                "SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA "
                "WHERE SCHEMA_NAME = :name"
            ),
            {"name": db_name},
        ).first()
        return row is not None
    if dialect in {"postgres", "postgresql"}:
        row = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": db_name},
        ).first()
        return row is not None
    if dialect in {"mssql", "sqlserver"}:
        row = conn.execute(
            text("SELECT name FROM sys.databases WHERE name = :name"),
            {"name": db_name},
        ).first()
        return row is not None
    if dialect == "oracle":
        row = conn.execute(
            text("SELECT username FROM all_users WHERE username = UPPER(:name)"),
            {"name": db_name},
        ).first()
        return row is not None
    return False


def _drop_server_database(conn: Any, dialect: str, db_name: str) -> None:
    if dialect in {"mysql", "mariadb"}:
        conn.execute(text(f"DROP DATABASE IF EXISTS `{db_name}`"))
    elif dialect in {"postgres", "postgresql"}:
        conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :name AND pid <> pg_backend_pid()"
            ),
            {"name": db_name},
        )
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    elif dialect in {"mssql", "sqlserver"}:
        conn.execute(
            text(
                f"IF DB_ID('{db_name}') IS NOT NULL "
                f"BEGIN ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE [{db_name}]; END"
            )
        )
    elif dialect == "oracle":
        conn.execute(text(f'DROP USER "{db_name.upper()}" CASCADE'))


def _create_server_database(
    conn: Any, dialect: str, db_name: str, server_cfg: ConnectionConfig
) -> ConnectionConfig:
    if dialect in {"mysql", "mariadb"}:
        conn.execute(
            text(
                f"CREATE DATABASE `{db_name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        )
        return ConnectionConfig(
            db_type=dialect,
            host=server_cfg.host,
            port=server_cfg.port,
            user=server_cfg.user,
            password=server_cfg.password,
            database=db_name,
        )

    if dialect in {"postgres", "postgresql"}:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        return ConnectionConfig(
            db_type=dialect,
            host=server_cfg.host,
            port=server_cfg.port,
            user=server_cfg.user,
            password=server_cfg.password,
            database=db_name,
        )

    if dialect in {"mssql", "sqlserver"}:
        conn.execute(text(f"CREATE DATABASE [{db_name}]"))
        return ConnectionConfig(
            db_type=dialect,
            host=server_cfg.host,
            port=server_cfg.port,
            user=server_cfg.user,
            password=server_cfg.password,
            database=db_name,
        )

    if dialect == "oracle":
        schema_user = db_name.upper()
        schema_pwd = server_cfg.password or "DemoSchema123!"
        conn.execute(text(f'CREATE USER "{schema_user}" IDENTIFIED BY "{schema_pwd}" QUOTA UNLIMITED ON USERS'))
        conn.execute(text(f'GRANT CONNECT, RESOURCE TO "{schema_user}"'))
        return ConnectionConfig(
            db_type="oracle",
            host=server_cfg.host,
            port=server_cfg.port,
            user=schema_user,
            password=schema_pwd,
            database=server_cfg.database,
            extra={"service_name": server_cfg.extra.get("service_name") or server_cfg.database},
        )

    raise ValueError(f"Unsupported dialect: {dialect}")


def provision_sample_database(
    server_cfg: ConnectionConfig,
    new_db_name: str = DEFAULT_SAMPLE_DB_NAME,
    replace_existing: bool = False,
) -> dict[str, Any]:
    """Create a new sample database on the user's server and seed it with cross-dialect tables.

    Never drops or modifies an existing database unless ``replace_existing=True``.
    """
    dialect = server_cfg.db_type.strip().lower()
    try:
        resolved_name = validate_database_name(dialect, new_db_name)
    except ValueError as exc:
        return {"ok": False, "status": "invalid_name", "message": str(exc)}

    if dialect == "sqlite":
        db_path = Path(resolved_name)
        if db_path.exists() and not replace_existing:
            return {
                "ok": False,
                "status": "exists",
                "requires_confirmation": True,
                "database": str(db_path),
                "message": f"SQLite database '{db_path}' already exists. Replace it?",
            }
        try:
            if db_path.exists() and replace_existing:
                db_path.unlink()
            db_path.parent.mkdir(parents=True, exist_ok=True)
            seeded_cfg = ConnectionConfig(db_type="sqlite", database=str(db_path))
            tables = seed_rich_sample_database(seeded_cfg, include_demo_anomalies=False)
            return {
                "ok": True,
                "status": "created",
                "database": str(db_path),
                "tables": tables,
                "seeded_config": seeded_cfg,
                "message": f"Created sample SQLite database '{db_path}' with {len(tables)} tables.",
            }
        except Exception as exc:
            safe_err = _sanitize_msg(str(exc), server_cfg.password)
            return {
                "ok": False,
                "status": "permission_denied" if is_permission_error(exc) else "error",
                "message": safe_err,
            }

    engine = None
    try:
        engine = _admin_engine(server_cfg)
        with engine.connect() as conn:
            if _database_exists(conn, dialect, resolved_name):
                if not replace_existing:
                    return {
                        "ok": False,
                        "status": "exists",
                        "requires_confirmation": True,
                        "database": resolved_name,
                        "message": (
                            f"Database '{resolved_name}' already exists on this {dialect} server. "
                            "Do you want to replace it?"
                        ),
                    }
                _drop_server_database(conn, dialect, resolved_name)

            seeded_cfg = _create_server_database(conn, dialect, resolved_name, server_cfg)

        tables = seed_rich_sample_database(seeded_cfg, include_demo_anomalies=False)
        return {
            "ok": True,
            "status": "created",
            "database": resolved_name,
            "tables": tables,
            "seeded_config": seeded_cfg,
            "message": f"Created sample database '{resolved_name}' on {dialect} with {len(tables)} tables.",
        }
    except Exception as exc:
        safe_err = _sanitize_msg(str(exc), server_cfg.password)
        if is_permission_error(exc):
            return {
                "ok": False,
                "status": "permission_denied",
                "message": (
                    "Permission denied: your database user does not have privileges to create "
                    f"databases on this {dialect} server. Ask an admin for CREATE DATABASE privileges "
                    "or create an empty database and use Mode 1."
                ),
            }
        return {
            "ok": False,
            "status": "error",
            "message": safe_err,
        }
    finally:
        if engine is not None:
            engine.dispose()


def drop_demo_database(server_cfg: ConnectionConfig, db_name: str) -> tuple[bool, str]:
    """Drop a single demo database previously created by this app."""
    dialect = server_cfg.db_type.strip().lower()
    if dialect == "sqlite":
        try:
            db_path = Path(db_name)
            if db_path.exists():
                db_path.unlink()
            return True, f"Removed SQLite demo database '{db_name}'."
        except Exception as exc:
            return False, str(exc)

    engine = None
    try:
        resolved_name = validate_database_name(dialect, db_name)
        engine = _admin_engine(server_cfg)
        with engine.connect() as conn:
            _drop_server_database(conn, dialect, resolved_name)
        return True, f"Removed demo database '{resolved_name}' from {dialect}."
    except Exception as exc:
        return False, _sanitize_msg(str(exc), server_cfg.password)
    finally:
        if engine is not None:
            engine.dispose()
