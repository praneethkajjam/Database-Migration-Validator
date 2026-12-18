"""Rich cross-dialect sample database generator for Demo and Mode 2."""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import sqlite3
import sys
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
from sqlalchemy.pool import NullPool

from adapters import get_adapter
from adapters.base import ConnectionConfig
from adapters.ssrf import SSRFBlockedError, validate_database_target

logger = logging.getLogger(__name__)

DEMO_DIR_NAME = "demo_data"
DEFAULT_SAMPLE_DB_NAME = "migration_demo_source"
DEFAULT_TARGET_DB_NAME = "migration_demo_target"
DEMO_FAILED_EXPLANATION = (
    "This table was made to fail on purpose so you can see how errors are reported."
)
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")

DEMO_SIZE_PRESETS: dict[str, dict[str, Any]] = {
    "small": {
        "size": "small",
        "label": "Small",
        "subtitle": "Finishes in a few seconds",
        "departments": 10,
        "employees": 500,
        "projects": 60,
        "assignments_per_emp": 2,
        "activity_logs": 800,
        "notes": 30,
        "orders": 25,
        "partial_rows": 600,
        "partial_bad_idx": 560,
        "batch_size": 500,
        "planned_rows": 3030,
    },
    "medium": {
        "size": "medium",
        "label": "Medium",
        "subtitle": "Balanced workload (~15,000 rows)",
        "departments": 15,
        "employees": 2000,
        "projects": 120,
        "assignments_per_emp": 2,
        "activity_logs": 7500,
        "notes": 150,
        "orders": 100,
        "partial_rows": 1200,
        "partial_bad_idx": 1100,
        "batch_size": 500,
        "planned_rows": 14990,
    },
    "large": {
        "size": "large",
        "label": "Large",
        "subtitle": "High-volume test (50,000+ rows)",
        "departments": 20,
        "employees": 5000,
        "projects": 200,
        "assignments_per_emp": 2,
        "activity_logs": 34000,
        "notes": 250,
        "orders": 200,
        "partial_rows": 1500,
        "partial_bad_idx": 1100,
        "batch_size": 1000,
        "planned_rows": 51175,
    },
}


def normalize_demo_size(size: str | None) -> str:
    s = (size or "small").strip().lower()
    return s if s in DEMO_SIZE_PRESETS else "small"


def get_demo_size_info(size: str | None = None) -> dict[str, Any]:
    key = normalize_demo_size(size)
    p = DEMO_SIZE_PRESETS[key]
    return {
        "size": key,
        "label": p["label"],
        "subtitle": p["subtitle"],
        "planned_rows": p["planned_rows"],
        "batch_size": p["batch_size"],
    }


def _chunked_insert(conn: Any, table: Table, rows: list[dict[str, Any]], chunk_size: int = 1000) -> None:
    """Insert rows in small batches to respect parameter limits across all dialects."""
    for start in range(0, len(rows), chunk_size):
        conn.execute(table.insert(), rows[start : start + chunk_size])


def _seed_problematic_table(engine: Any, dialect: str) -> None:
    """Create one intentionally problematic table compatible with the source dialect."""
    d = dialect.lower()
    if d == "sqlite":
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
        return

    if d in {"postgres", "postgresql"}:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE problematic_records ("
                    "id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER REFERENCES problematic_records(id) DEFERRABLE INITIALLY DEFERRED, "
                    "description VARCHAR(200))"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO problematic_records (id, parent_id, description) VALUES "
                    "(1, 2, 'child row referencing later parent id (fails immediate FK on target)'), "
                    "(2, NULL, 'parent row'), "
                    "(3, 2, 'valid child row')"
                )
            )
        return

    if d in {"mysql", "mariadb"}:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE problematic_records ("
                    "id INT PRIMARY KEY, "
                    "parent_id INT NULL, "
                    "description VARCHAR(200), "
                    "CONSTRAINT fk_prob_self FOREIGN KEY (parent_id) REFERENCES problematic_records(id))"
                )
            )
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            try:
                conn.execute(
                    text(
                        "INSERT INTO problematic_records (id, parent_id, description) VALUES "
                        "(1, 2, 'child row referencing later parent id (fails FK check on target)'), "
                        "(2, NULL, 'parent row'), "
                        "(3, 2, 'valid child row')"
                    )
                )
            finally:
                conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        return

    if d in {"mssql", "sqlserver"}:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE problematic_records ("
                    "id INT PRIMARY KEY, "
                    "parent_id INT NULL, "
                    "description NVARCHAR(200), "
                    "CONSTRAINT fk_prob_self FOREIGN KEY (parent_id) REFERENCES problematic_records(id))"
                )
            )
            conn.execute(text("ALTER TABLE problematic_records NOCHECK CONSTRAINT fk_prob_self"))
            conn.execute(
                text(
                    "INSERT INTO problematic_records (id, parent_id, description) VALUES "
                    "(1, 2, 'child row referencing later parent id'), "
                    "(2, NULL, 'parent row'), "
                    "(3, 2, 'valid child row')"
                )
            )
            conn.execute(text("ALTER TABLE problematic_records CHECK CONSTRAINT fk_prob_self"))
        return

    if d == "oracle":
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE problematic_records ("
                    "id NUMBER(10) PRIMARY KEY, "
                    "parent_id NUMBER(10) REFERENCES problematic_records(id) DEFERRABLE INITIALLY DEFERRED, "
                    "description VARCHAR2(200))"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO problematic_records (id, parent_id, description) "
                    "VALUES (1, 2, 'child row referencing later parent id')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO problematic_records (id, parent_id, description) "
                    "VALUES (2, NULL, 'parent row')"
                )
            )


def seed_rich_sample_database(
    config: ConnectionConfig,
    include_demo_anomalies: bool = False,
    include_problematic: bool = True,
    size: str = "small",
) -> list[str]:
    """Populate a database with 9-10 tables compatible with every supported dialect.

    When ``include_demo_anomalies`` is True (SQLite demo mode), creates 10 tables
    including ``partial_sync_records`` and ``problematic_records`` so the validation
    dashboard demonstrates correct, partial, and failed outcomes together.
    ``size`` selects Small (~3k rows), Medium (~15k rows), or Large (50k+ rows).
    """
    preset = DEMO_SIZE_PRESETS[normalize_demo_size(size)]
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

        base_depts = [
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
            "Infrastructure",
            "Compliance",
            "Analytics",
            "QA",
            "Mobile",
            "Cloud",
            "Reliability",
            "Payments",
            "Growth",
            "Core",
        ]
        dept_names = base_depts[: preset["departments"]]
        dept_rows = [
            {"dept_id": i + 1, "dept_name": name, "is_active": i % 4 != 3}
            for i, name in enumerate(dept_names)
        ]

        emp_count = preset["employees"]
        proj_count = preset["projects"]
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
            for i in range(1, emp_count + 1)
        ]

        base_dt = datetime(2024, 1, 1, 9, 0, 0)
        proj_rows = [
            {
                "project_id": i,
                "title": f"Migration Initiative #{i:02d}",
                "budget": round(50000.25 + i * 3750.5, 2),
                "created_at": base_dt + timedelta(days=i * 5, minutes=i * 7),
            }
            for i in range(1, proj_count + 1)
        ]

        # Ensure unique composite PK pairs
        seen_pairs: set[tuple[int, int]] = set()
        assign_rows: list[dict[str, Any]] = []
        for emp_id in range(1, emp_count + 1):
            for offset in range(preset["assignments_per_emp"]):
                proj_id = ((emp_id + offset * 17) % proj_count) + 1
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
        log_count = preset["activity_logs"]
        log_rows = [
            {
                "log_id": i,
                "emp_id": None if i % 40 == 0 else ((i - 1) % emp_count) + 1,
                "action": log_actions[i % len(log_actions)],
                "details": None if i % 15 == 0 else f"Automated event payload #{i}",
                "logged_at": base_dt + timedelta(hours=i),
            }
            for i in range(1, log_count + 1)
        ]

        note_count = preset["notes"]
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
            for i in range(4, note_count + 1)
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

        order_count = preset["orders"]
        order_rows = [
            {
                "id": i,
                "select": "priority" if i % 2 == 1 else "standard",
                "group": None if i % 4 == 0 else f"group_{i % 3}",
                "user": f"user_{i}",
            }
            for i in range(1, order_count + 1)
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
                p_count = preset["partial_rows"]
                p_bad_idx = preset["partial_bad_idx"]
                for idx in range(1, p_count + 1):
                    rec_date = "INVALID_DATE" if idx == p_bad_idx else (base_hire + timedelta(days=idx % 365)).isoformat()
                    partial_rows.append(
                        {
                            "id": idx,
                            "recorded_date": rec_date,
                            "metric_value": idx * 10,
                            "note": None if idx % 10 == 0 else f"Batch metric {idx}",
                        }
                    )
                for start in range(0, len(partial_rows), 500):
                    conn.execute(
                        text(
                            "INSERT INTO partial_sync_records (id, recorded_date, metric_value, note) "
                            "VALUES (:id, :recorded_date, :metric_value, :note)"
                        ),
                        partial_rows[start : start + 500],
                    )
            created_tables.append("partial_sync_records")

        if include_problematic or include_demo_anomalies:
            _seed_problematic_table(engine, config.db_type)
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
    size: str = "small",
) -> tuple[ConnectionConfig, ConnectionConfig, list[str]]:
    """Recreate demo_data/demo_source.db and return (source_cfg, target_cfg, seeded_tables)."""
    target_dir = reset_demo_directory(demo_dir)
    src_path = target_dir / "demo_source.db"
    tgt_path = target_dir / "demo_target.db"

    src_cfg = ConnectionConfig(db_type="sqlite", database=str(src_path))
    tgt_cfg = ConnectionConfig(db_type="sqlite", database=str(tgt_path))
    tables = seed_rich_sample_database(
        src_cfg, include_demo_anomalies=True, size=normalize_demo_size(size)
    )
    return src_cfg, tgt_cfg, tables


def break_demo_target_database(demo_dir: Path | None = None) -> dict[str, Any]:
    """Deliberately introduce row-count and value differences ONLY in demo_data/demo_target.db."""
    base_dir = (demo_dir or Path(DEMO_DIR_NAME)).resolve()
    tgt_path = (base_dir / "demo_target.db").resolve()
    if tgt_path.parent != base_dir or not tgt_path.exists():
        raise FileNotFoundError(
            "Demo target database does not exist yet. Run the demo first."
        )

    changes: list[dict[str, Any]] = []
    with sqlite3.connect(str(tgt_path)) as conn:
        delete_specs = [
            ("activity_logs", "log_id", 3),
            ("assignments", "rowid", 2),
            ("special_chars_notes", "note_id", 2),
        ]
        for tbl_name, order_col, limit_count in delete_specs:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (tbl_name,),
            ).fetchone()
            if not exists:
                continue
            cur = conn.execute(
                f'DELETE FROM "{tbl_name}" WHERE rowid IN ('
                f'SELECT rowid FROM "{tbl_name}" ORDER BY "{order_col}" DESC LIMIT ?)',
                (limit_count,),
            )
            deleted = int(cur.rowcount or 0)
            if deleted > 0:
                changes.append(
                    {
                        "table": tbl_name,
                        "action": "deleted_rows",
                        "count": deleted,
                        "detail": f"Deleted {deleted} rows from {tbl_name}",
                    }
                )

        emp_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='employees'"
        ).fetchone()
        if emp_exists:
            row = conn.execute(
                "SELECT emp_id, salary FROM employees ORDER BY emp_id ASC LIMIT 1"
            ).fetchone()
            if row is not None:
                emp_id_val, old_salary = row[0], row[1]
                new_salary = 999999.99 if old_salary != 999999.99 else 888888.88
                cur = conn.execute(
                    "UPDATE employees SET salary = ? WHERE emp_id = ?",
                    (new_salary, emp_id_val),
                )
                updated = int(cur.rowcount or 0)
                if updated > 0:
                    changes.append(
                        {
                            "table": "employees",
                            "action": "modified_value",
                            "count": updated,
                            "detail": (
                                f"Changed 1 salary value in employees "
                                f"(emp_id={emp_id_val}: {old_salary} -> {new_salary})"
                            ),
                        }
                    )
        conn.commit()

    summary_parts = [c["detail"] for c in changes]
    return {
        "ok": True,
        "target_file": str(tgt_path),
        "changes": changes,
        "message": (
            "Demo target modified cleanly (source file untouched): "
            + "; ".join(summary_parts)
            + "."
        ),
    }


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


def _admin_engine(server_cfg: ConnectionConfig, use_maintenance_db: bool = False):
    """Build a server-level SQLAlchemy engine (AUTOCOMMIT) with SSRF check and NullPool."""
    dialect = server_cfg.db_type.strip().lower()
    resolved = validate_database_target(server_cfg)
    pinned_host = server_cfg.host or "localhost"
    if resolved is not None and dialect not in {"postgres", "postgresql"}:
        pinned_host = (
            f"{resolved.pinned_ip}\\{resolved.instance_name}"
            if resolved.instance_name
            else resolved.pinned_ip
        )
    if dialect in {"mysql", "mariadb"}:
        url = URL.create(
            drivername="mysql+pymysql",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=pinned_host,
            port=server_cfg.port or 3306,
            database=None,
            query={"charset": "utf8mb4"},
        )
        return create_engine(url, isolation_level="AUTOCOMMIT", poolclass=NullPool, future=True)

    if dialect in {"postgres", "postgresql"}:
        pg_db = "postgres" if use_maintenance_db else (server_cfg.database or "postgres")
        url = URL.create(
            drivername="postgresql+psycopg2",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=server_cfg.host or "localhost",
            port=server_cfg.port or 5432,
            database=pg_db,
        )
        pg_kwargs: dict[str, Any] = {
            "isolation_level": "AUTOCOMMIT",
            "poolclass": NullPool,
            "future": True,
        }
        if resolved is not None:
            pg_kwargs["connect_args"] = {"hostaddr": resolved.pinned_ip}
        return create_engine(url, **pg_kwargs)

    if dialect in {"mssql", "sqlserver"}:
        url = URL.create(
            drivername="mssql+pymssql",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=pinned_host,
            port=server_cfg.port or 1433,
            database="master",
        )
        return create_engine(url, isolation_level="AUTOCOMMIT", poolclass=NullPool, future=True)

    if dialect == "oracle":
        service_name = server_cfg.extra.get("service_name") or server_cfg.database
        query = {"service_name": service_name} if service_name else {}
        url = URL.create(
            drivername="oracle+oracledb",
            username=server_cfg.user or None,
            password=server_cfg.password or None,
            host=pinned_host,
            port=server_cfg.port or 1521,
            query=query,
        )
        return create_engine(url, poolclass=NullPool, future=True)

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
    q = _quote_ident_for_dialect(dialect, db_name)
    if dialect in {"mysql", "mariadb"}:
        conn.execute(text(f"DROP DATABASE IF EXISTS {q}"))
    elif dialect in {"postgres", "postgresql"}:
        conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :name AND pid <> pg_backend_pid()"
            ),
            {"name": db_name},
        )
        conn.execute(text(f"DROP DATABASE IF EXISTS {q}"))
    elif dialect in {"mssql", "sqlserver"}:
        safe_lit = db_name.replace("'", "''")
        conn.execute(
            text(
                f"IF DB_ID(N'{safe_lit}') IS NOT NULL "
                f"BEGIN ALTER DATABASE {q} SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"DROP DATABASE {q}; END"
            )
        )
    elif dialect == "oracle":
        q_upper = _quote_ident_for_dialect(dialect, db_name.upper())
        conn.execute(text(f"DROP USER {q_upper} CASCADE"))


def _create_server_database(
    conn: Any, dialect: str, db_name: str, server_cfg: ConnectionConfig
) -> ConnectionConfig:
    q = _quote_ident_for_dialect(dialect, db_name)
    if dialect in {"mysql", "mariadb"}:
        conn.execute(
            text(
                f"CREATE DATABASE {q} "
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
        conn.execute(text(f"CREATE DATABASE {q} ENCODING 'UTF8'"))
        return ConnectionConfig(
            db_type=dialect,
            host=server_cfg.host,
            port=server_cfg.port,
            user=server_cfg.user,
            password=server_cfg.password,
            database=db_name,
        )

    if dialect in {"mssql", "sqlserver"}:
        conn.execute(text(f"CREATE DATABASE {q}"))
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
        q_user = _quote_ident_for_dialect(dialect, schema_user)
        schema_pwd = server_cfg.password or "DemoSchema123!"
        conn.execute(text(f'CREATE USER {q_user} IDENTIFIED BY "{schema_pwd}" QUOTA UNLIMITED ON USERS'))
        conn.execute(text(f"GRANT CONNECT, RESOURCE TO {q_user}"))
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


# ---------------------------------------------------------------------------
# Optional target database naming, sanitization & same-server detection
# ---------------------------------------------------------------------------

DEFAULT_TARGET_DATA_DIR = "data"

_DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "mariadb": 3306,
    "postgres": 5432,
    "postgresql": 5432,
    "mssql": 1433,
    "sqlserver": 1433,
    "oracle": 1521,
}

_DIALECT_MAX_DB_NAME_LEN: dict[str, int] = {
    "postgres": 63,
    "postgresql": 63,
    "mysql": 64,
    "mariadb": 64,
    "mssql": 128,
    "sqlserver": 128,
    "oracle": 128,
}

_RESERVED_DB_NAMES: set[str] = {
    "admin",
    "all",
    "alter",
    "and",
    "any",
    "as",
    "begin",
    "between",
    "by",
    "case",
    "check",
    "column",
    "constraint",
    "create",
    "database",
    "databases",
    "default",
    "delete",
    "desc",
    "distinct",
    "drop",
    "else",
    "end",
    "exists",
    "false",
    "for",
    "from",
    "full",
    "grant",
    "group",
    "having",
    "in",
    "index",
    "information_schema",
    "inner",
    "insert",
    "into",
    "is",
    "join",
    "key",
    "left",
    "like",
    "limit",
    "master",
    "model",
    "msdb",
    "mysql",
    "not",
    "null",
    "on",
    "or",
    "order",
    "outer",
    "performance_schema",
    "postgres",
    "primary",
    "public",
    "references",
    "right",
    "select",
    "set",
    "sys",
    "system",
    "table",
    "tempdb",
    "template0",
    "template1",
    "then",
    "to",
    "true",
    "union",
    "unique",
    "update",
    "user",
    "values",
    "where",
    "with",
}


def extract_source_base_name(source_cfg: ConnectionConfig) -> str:
    """Derive a clean base database name from the source connection config."""
    dialect = (source_cfg.db_type or "").strip().lower()
    if dialect == "sqlite":
        stem = Path((source_cfg.database or "").strip()).stem
        return stem or "migrated_db"
    raw = (
        (source_cfg.database or "").strip()
        or (source_cfg.extra.get("service_name") or "").strip()
        or "migrated_db"
    )
    return raw


def sanitize_database_name_for_dialect(db_type: str, raw_name: str) -> tuple[str, bool, str | None]:
    """Sanitize a database name according to target dialect rules.

    Returns ``(sanitized_name, was_changed, explanation)``.
    """
    dialect = (db_type or "").strip().lower()
    original = (raw_name or "").strip()

    if dialect == "sqlite":
        stem = Path(original).stem if original.lower().endswith((".db", ".sqlite")) else original
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", stem).strip(" .")
        cleaned = re.sub(r"_+", "_", cleaned) or "migrated_db"
        changed = cleaned != stem
        reason = "Invalid filename characters were replaced." if changed else None
        return cleaned, changed, reason

    max_len = _DIALECT_MAX_DB_NAME_LEN.get(dialect, 63)
    reasons: list[str] = []

    candidate = original or "migrated_db"
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", candidate)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "migrated_db"
        reasons.append("replaced empty or unsupported name")
    elif cleaned != candidate:
        reasons.append("replaced unsupported characters")

    if not re.match(r"^[A-Za-z_]", cleaned):
        cleaned = f"db_{cleaned}"
        reasons.append("added letter prefix")

    if dialect in {"postgres", "postgresql"} and cleaned != cleaned.lower():
        cleaned = cleaned.lower()
        reasons.append("converted to lowercase for PostgreSQL")

    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("_") or cleaned[:max_len]
        reasons.append(f"shortened to {max_len} characters")

    if cleaned.lower() in _RESERVED_DB_NAMES:
        suffix = "_db"
        cleaned = f"{cleaned[: max_len - len(suffix)]}{suffix}"
        reasons.append("avoided reserved keyword")

    changed = cleaned != original
    explanation = (
        f"Adjusted for {dialect} naming rules ({', '.join(reasons)})."
        if changed and reasons
        else None
    )
    return cleaned, changed, explanation


def build_sqlite_target_path(
    base_name: str, target_folder: str | None = None, suffix: str = ""
) -> Path:
    """Resolve an SQLite target file path inside ``target_folder`` (default ``data/``)."""
    folder_raw = (target_folder or "").strip() or DEFAULT_TARGET_DATA_DIR
    stem, _, _ = sanitize_database_name_for_dialect("sqlite", base_name)
    if suffix:
        stem = f"{stem}{suffix}"
    filename = stem if stem.lower().endswith((".db", ".sqlite")) else f"{stem}.db"
    return (Path(folder_raw) / filename).resolve()


def _db_names_equal(dialect: str, name_a: str, name_b: str) -> bool:
    a = (name_a or "").strip()
    b = (name_b or "").strip()
    if not a or not b:
        return False
    d = (dialect or "").strip().lower()
    if d in {"mssql", "sqlserver", "postgres", "postgresql", "oracle"}:
        return a.lower() == b.lower()
    if d in {"mysql", "mariadb"}:
        if sys.platform.startswith("win"):
            return a.lower() == b.lower()
        return a == b
    return a.lower() == b.lower()


def _split_host_and_instance(cfg: ConnectionConfig) -> tuple[str, str]:
    raw_host = (cfg.host or "").strip()
    instance = str(cfg.extra.get("instance") or "").strip()
    dialect = (cfg.db_type or "").strip().lower()
    if dialect in {"mssql", "sqlserver"} and "\\" in raw_host:
        host_part, _, inst_part = raw_host.partition("\\")
        return host_part.strip(), (instance or inst_part.strip()).lower()
    return raw_host, instance.lower()


def _effective_port(cfg: ConnectionConfig) -> int | None:
    if cfg.port is not None and int(cfg.port) > 0:
        return int(cfg.port)
    dialect = (cfg.db_type or "").strip().lower()
    return _DEFAULT_PORTS.get(dialect)


def _local_host_names() -> set[str]:
    names = {"", "localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"}
    for candidate in (socket.gethostname(), socket.getfqdn()):
        if candidate:
            low = candidate.strip().lower()
            names.add(low)
            names.add(low.split(".")[0])
    return names


def _resolve_host_ips(host: str) -> set[str]:
    cleaned = (host or "").strip().strip("[]").lower()
    if not cleaned or cleaned in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return {"127.0.0.1", "::1"}
    ips: set[str] = set()
    try:
        ip_obj = ipaddress.ip_address(cleaned)
        if ip_obj.is_loopback:
            return {"127.0.0.1", "::1"}
        return {str(ip_obj)}
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(cleaned, None, proto=socket.IPPROTO_TCP)
    except OSError:
        try:
            infos = socket.getaddrinfo(cleaned, None)
        except OSError:
            infos = []
    for info in infos:
        addr = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(addr.split("%")[0])
            if ip_obj.is_loopback:
                ips.update({"127.0.0.1", "::1"})
            else:
                ips.add(str(ip_obj))
        except ValueError:
            ips.add(addr.lower())
    return ips


def _local_machine_ips() -> set[str]:
    ips = {"127.0.0.1", "::1"}
    for name in (socket.gethostname(), socket.getfqdn()):
        if name:
            ips.update(_resolve_host_ips(name))
    return ips


def _hosts_match(host_a: str, host_b: str) -> bool:
    a = (host_a or "").strip().strip("[]").lower() or "localhost"
    b = (host_b or "").strip().strip("[]").lower() or "localhost"
    if a == b:
        return True
    local_names = _local_host_names()
    local_ips = _local_machine_ips()
    a_ips = _resolve_host_ips(a)
    b_ips = _resolve_host_ips(b)
    a_is_local = a in local_names or bool(a_ips & local_ips)
    b_is_local = b in local_names or bool(b_ips & local_ips)
    if a_is_local and b_is_local:
        return True
    if a_ips and b_ips and bool(a_ips & b_ips):
        return True
    return False


def _dialect_family(dialect: str) -> str:
    d = (dialect or "").strip().lower()
    if d in {"mysql", "mariadb"}:
        return "mysql"
    if d in {"postgres", "postgresql"}:
        return "postgres"
    if d in {"mssql", "sqlserver"}:
        return "mssql"
    return d


def fetch_server_fingerprint(cfg: ConnectionConfig) -> dict[str, Any] | None:
    """Query a lightweight server identity fingerprint for same-server detection.

    Returns ``None`` for SQLite or if the server cannot be queried.
    """
    dialect = (cfg.db_type or "").strip().lower()
    if not dialect or dialect == "sqlite":
        return None
    family = _dialect_family(dialect)
    engine = None
    try:
        engine = _admin_engine(cfg, use_maintenance_db=True)
        with engine.connect() as conn:
            if family == "mysql":
                row = conn.execute(text("SELECT @@server_uuid")).first()
                if row and row[0]:
                    return {"family": "mysql", "kind": "uuid", "value": str(row[0]).strip().lower()}
                row2 = conn.execute(text("SELECT @@hostname, @@port")).first()
                if row2:
                    return {
                        "family": "mysql",
                        "kind": "host_port",
                        "value": f"{str(row2[0] or '').strip().lower()}:{row2[1]}",
                    }
            elif family == "postgres":
                try:
                    row = conn.execute(text("SELECT system_identifier::text FROM pg_control_system()")).first()
                    if row and row[0]:
                        return {"family": "postgres", "kind": "system_id", "value": str(row[0]).strip()}
                except Exception:
                    pass
                row2 = conn.execute(
                    text(
                        "SELECT COALESCE(inet_server_addr()::text, ''), "
                        "COALESCE(inet_server_port()::text, '')"
                    )
                ).first()
                if row2 and (row2[0] or row2[1]):
                    return {
                        "family": "postgres",
                        "kind": "addr_port",
                        "value": f"{str(row2[0]).strip().lower()}:{str(row2[1]).strip()}",
                    }
            elif family == "mssql":
                row = conn.execute(text("SELECT CAST(@@SERVERNAME AS NVARCHAR(256))")).first()
                if row and row[0]:
                    return {"family": "mssql", "kind": "servername", "value": str(row[0]).strip().lower()}
    except Exception:
        return None
    finally:
        if engine is not None:
            engine.dispose()
    return None


def detect_same_server(
    source_cfg: ConnectionConfig,
    target_cfg: ConnectionConfig,
    source_fingerprint: dict[str, Any] | None = None,
    target_fingerprint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare host/port/instance and optional server fingerprints without using credentials."""
    src_dialect = (source_cfg.db_type or "").strip().lower()
    tgt_dialect = (target_cfg.db_type or "").strip().lower()
    if not src_dialect or not tgt_dialect:
        return {"same_server": False, "reason": "Database type not selected", "same_sqlite_file": False}

    if src_dialect == "sqlite" and tgt_dialect == "sqlite":
        src_path = (source_cfg.database or "").strip()
        tgt_path = (target_cfg.database or "").strip()
        if src_path and tgt_path:
            same_file = os.path.normcase(str(Path(src_path).resolve())) == os.path.normcase(
                str(Path(tgt_path).resolve())
            )
            return {
                "same_server": same_file,
                "same_sqlite_file": same_file,
                "reason": "Resolved SQLite file path matches source" if same_file else "Different SQLite file paths",
            }
        return {"same_server": False, "same_sqlite_file": False, "reason": "SQLite target path not yet resolved"}

    if src_dialect == "sqlite" or tgt_dialect == "sqlite":
        return {"same_server": False, "same_sqlite_file": False, "reason": "SQLite and server databases"}

    src_host, src_inst = _split_host_and_instance(source_cfg)
    tgt_host, tgt_inst = _split_host_and_instance(target_cfg)
    src_port = _effective_port(source_cfg)
    tgt_port = _effective_port(target_cfg)

    hosts_equal = _hosts_match(src_host, tgt_host)
    ports_equal = src_port == tgt_port
    # For SQL Server, require matching instance name too
    src_is_mssql = _dialect_family(src_dialect) == "mssql"
    tgt_is_mssql = _dialect_family(tgt_dialect) == "mssql"
    instance_equal = (src_inst == tgt_inst) if (src_is_mssql or tgt_is_mssql) else True

    if hosts_equal and ports_equal and instance_equal:
        return {
            "same_server": True,
            "same_sqlite_file": False,
            "reason": "Normalized host and port match",
        }

    # Check strong server fingerprint if available (e.g. Docker/CNAME alias to same server)
    if (
        source_fingerprint
        and target_fingerprint
        and source_fingerprint.get("family") == target_fingerprint.get("family")
    ):
        kind_s = source_fingerprint.get("kind")
        kind_t = target_fingerprint.get("kind")
        if kind_s == kind_t and kind_s in {"uuid", "system_id"}:
            if source_fingerprint.get("value") and source_fingerprint.get("value") == target_fingerprint.get("value"):
                return {
                    "same_server": True,
                    "same_sqlite_file": False,
                    "reason": "Server fingerprint matches",
                }
        elif kind_s == kind_t and kind_s in {"host_port", "addr_port", "servername"}:
            # Avoid false positives across different client-mapped container ports on localhost
            if ports_equal and source_fingerprint.get("value") == target_fingerprint.get("value"):
                return {
                    "same_server": True,
                    "same_sqlite_file": False,
                    "reason": "Server address fingerprint matches",
                }

    return {"same_server": False, "same_sqlite_file": False, "reason": "Different server host or port"}


def _list_existing_tables(cfg: ConnectionConfig) -> list[str]:
    try:
        with get_adapter(cfg) as adapter:
            return adapter.list_tables()
    except Exception:
        return []


def _find_next_available_db_name(
    dialect: str, base_name: str, check_exists_fn: Any
) -> str:
    stem_base = base_name if base_name.endswith("_migrated") else f"{base_name}_migrated"
    first_cand, _, _ = sanitize_database_name_for_dialect(dialect, stem_base)
    if not check_exists_fn(first_cand):
        return first_cand
    for idx in range(2, 50):
        cand, _, _ = sanitize_database_name_for_dialect(dialect, f"{stem_base}_{idx}")
        if not check_exists_fn(cand):
            return cand
    return first_cand


def resolve_target_database_plan(
    source_cfg: ConnectionConfig,
    target_cfg: ConnectionConfig,
    target_folder: str | None = None,
    source_fingerprint: dict[str, Any] | None = None,
    target_fingerprint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute resolved target database name, same-server status, collision checks, and existence."""
    src_dialect = (source_cfg.db_type or "").strip().lower()
    tgt_dialect = (target_cfg.db_type or "").strip().lower()
    raw_target = (target_cfg.database or "").strip()
    target_was_empty = raw_target == ""
    source_base = extract_source_base_name(source_cfg)

    if not src_dialect or not tgt_dialect:
        return {
            "ok": False,
            "blocked": True,
            "block_reason": "Select both source and target database types first.",
            "same_server": False,
            "target_database_name": raw_target,
            "target_name_was_empty": target_was_empty,
            "exists": False,
            "will_create": False,
            "existing_tables": [],
            "preview_text": "",
        }

    # --- SQLite Target ---
    if tgt_dialect == "sqlite":
        src_resolved = (
            os.path.normcase(str(Path(source_cfg.database).resolve()))
            if src_dialect == "sqlite" and (source_cfg.database or "").strip()
            else None
        )
        auto_renamed = False
        auto_rename_reason = None
        if target_was_empty:
            cand_path = build_sqlite_target_path(source_base, target_folder)
            if src_resolved and os.path.normcase(str(cand_path)) == src_resolved:
                cand_path = build_sqlite_target_path(source_base, target_folder, suffix="_migrated")
                auto_renamed = True
                auto_rename_reason = (
                    f"Target is on the same server as source, so the database was named "
                    f"'{cand_path.stem}' to protect your source data."
                )
            resolved_str = str(cand_path)
            # Strip .db for logical name display/sanitization notice
            display_name = str(cand_path)
            sanitized_changed = False
            sanitize_reason = None
        else:
            cand_path = Path(raw_target).resolve()
            resolved_str = str(cand_path)
            display_name = resolved_str
            sanitized_changed = False
            sanitize_reason = None
            if src_resolved and os.path.normcase(resolved_str) == src_resolved:
                return {
                    "ok": True,
                    "blocked": True,
                    "block_reason": "Source and target would be the same database. Enter a different target name.",
                    "same_server": True,
                    "target_database_name": display_name,
                    "resolved_database": resolved_str,
                    "target_name_was_empty": target_was_empty,
                    "sanitized_changed": False,
                    "sanitize_reason": None,
                    "auto_renamed": False,
                    "auto_rename_reason": None,
                    "exists": cand_path.exists(),
                    "will_create": False,
                    "existing_tables": [],
                    "suggested_alternative": str(
                        build_sqlite_target_path(source_base, str(cand_path.parent), suffix="_migrated")
                    ),
                    "preview_text": f"Target database: {display_name} (same as source)",
                    "oracle_blocked": False,
                }

        exists = cand_path.exists()
        existing_tables = _list_existing_tables(ConnectionConfig(db_type="sqlite", database=resolved_str)) if exists else []
        alt = None
        if exists:
            parent_dir = str(cand_path.parent)
            alt_path = _find_next_available_db_name(
                "sqlite",
                cand_path.stem,
                lambda stem: build_sqlite_target_path(stem, parent_dir).exists(),
            )
            alt = str(build_sqlite_target_path(alt_path, parent_dir))
        same_srv = bool(src_resolved and os.path.normcase(resolved_str) == src_resolved)
        status_label = "(already exists)" if exists else "(will be created)"
        return {
            "ok": True,
            "blocked": False,
            "block_reason": None,
            "same_server": same_srv,
            "target_database_name": display_name,
            "resolved_database": resolved_str,
            "target_name_was_empty": target_was_empty,
            "sanitized_changed": sanitized_changed,
            "sanitize_reason": sanitize_reason,
            "auto_renamed": auto_renamed,
            "auto_rename_reason": auto_rename_reason,
            "exists": exists,
            "will_create": not exists,
            "existing_tables": existing_tables,
            "suggested_alternative": alt,
            "preview_text": f"Target database: {display_name} {status_label}",
            "oracle_blocked": False,
        }

    # --- Server Targets (MySQL, Postgres, MSSQL, Oracle) ---
    srv_check = detect_same_server(source_cfg, target_cfg, source_fingerprint, target_fingerprint)
    same_server = bool(srv_check["same_server"])

    if tgt_dialect == "oracle":
        entered = raw_target or (target_cfg.extra.get("service_name") or "").strip()
        if not entered:
            return {
                "ok": False,
                "blocked": True,
                "block_reason": (
                    "Cannot create Oracle database automatically. Ask your DBA for a service or schema."
                ),
                "oracle_blocked": True,
                "same_server": same_server,
                "target_database_name": "",
                "resolved_database": "",
                "target_name_was_empty": True,
                "sanitized_changed": False,
                "sanitize_reason": None,
                "auto_renamed": False,
                "auto_rename_reason": None,
                "exists": False,
                "will_create": False,
                "existing_tables": [],
                "suggested_alternative": None,
                "preview_text": "Target database: Oracle service/schema required",
            }
        oracle_cfg = ConnectionConfig(
            db_type="oracle",
            host=target_cfg.host,
            port=target_cfg.port,
            user=target_cfg.user,
            password=target_cfg.password,
            database=entered,
            extra={**target_cfg.extra, "service_name": entered},
        )
        if same_server and _db_names_equal("oracle", entered, source_base):
            return {
                "ok": True,
                "blocked": True,
                "block_reason": "Source and target would be the same database. Enter a different target name.",
                "oracle_blocked": False,
                "same_server": True,
                "target_database_name": entered,
                "resolved_database": entered,
                "target_name_was_empty": False,
                "sanitized_changed": False,
                "sanitize_reason": None,
                "auto_renamed": False,
                "auto_rename_reason": None,
                "exists": True,
                "will_create": False,
                "existing_tables": [],
                "suggested_alternative": None,
                "preview_text": f"Target database: {entered} (same as source)",
            }
        existing_tables = _list_existing_tables(oracle_cfg)
        return {
            "ok": True,
            "blocked": False,
            "block_reason": None,
            "oracle_blocked": False,
            "same_server": same_server,
            "target_database_name": entered,
            "resolved_database": entered,
            "target_name_was_empty": False,
            "sanitized_changed": False,
            "sanitize_reason": None,
            "auto_renamed": False,
            "auto_rename_reason": None,
            "exists": True,
            "will_create": False,
            "existing_tables": existing_tables,
            "suggested_alternative": None,
            "preview_text": f"Target database: {entered} (existing Oracle service)",
        }

    # MySQL / Postgres / MSSQL
    auto_renamed = False
    auto_rename_reason = None
    raw_candidate = source_base if target_was_empty else raw_target
    sanitized, sanitized_changed, sanitize_reason = sanitize_database_name_for_dialect(tgt_dialect, raw_candidate)

    if same_server and target_was_empty:
        # Never collide on same server when target name was omitted
        if _db_names_equal(tgt_dialect, sanitized, source_base):
            renamed_raw = f"{sanitized}_migrated"
            sanitized, _, _ = sanitize_database_name_for_dialect(tgt_dialect, renamed_raw)
            auto_renamed = True
            sanitized_changed = False
            sanitize_reason = None
            auto_rename_reason = (
                f"Target is on the same server as source, so the database was named "
                f"'{sanitized}' to protect your source data."
            )
    elif same_server and (
        _db_names_equal(tgt_dialect, sanitized, source_base)
        or _db_names_equal(tgt_dialect, raw_target, source_base)
    ):
        return {
            "ok": True,
            "blocked": True,
            "block_reason": "Source and target would be the same database. Enter a different target name.",
            "oracle_blocked": False,
            "same_server": True,
            "target_database_name": sanitized,
            "resolved_database": sanitized,
            "target_name_was_empty": target_was_empty,
            "sanitized_changed": sanitized_changed,
            "sanitize_reason": sanitize_reason,
            "auto_renamed": False,
            "auto_rename_reason": None,
            "exists": True,
            "will_create": False,
            "existing_tables": [],
            "suggested_alternative": None,
            "preview_text": f"Target database: {sanitized} (same as source)",
        }

    # Check server existence when credentials are provided
    exists = False
    existing_tables: list[str] = []
    suggested_alt: str | None = None
    server_check_error: str | None = None
    has_creds = bool((target_cfg.host or "").strip())
    if has_creds:
        engine = None
        try:
            engine = _admin_engine(target_cfg, use_maintenance_db=True)
            with engine.connect() as conn:
                exists = _database_exists(conn, tgt_dialect, sanitized)
                if exists:
                    resolved_cfg = ConnectionConfig(
                        db_type=tgt_dialect,
                        host=target_cfg.host,
                        port=target_cfg.port,
                        user=target_cfg.user,
                        password=target_cfg.password,
                        database=sanitized,
                        extra=dict(target_cfg.extra),
                    )
                    existing_tables = _list_existing_tables(resolved_cfg)
                    suggested_alt = _find_next_available_db_name(
                        tgt_dialect,
                        source_base if auto_renamed else sanitized,
                        lambda cand: _database_exists(conn, tgt_dialect, cand),
                    )
        except Exception as exc:
            server_check_error = _sanitize_msg(str(exc), target_cfg.password)
        finally:
            if engine is not None:
                engine.dispose()

    status_label = "(already exists)" if exists else "(will be created)"
    return {
        "ok": True,
        "blocked": False,
        "block_reason": None,
        "oracle_blocked": False,
        "same_server": same_server,
        "target_database_name": sanitized,
        "resolved_database": sanitized,
        "target_name_was_empty": target_was_empty,
        "sanitized_changed": sanitized_changed,
        "sanitize_reason": sanitize_reason,
        "auto_renamed": auto_renamed,
        "auto_rename_reason": auto_rename_reason,
        "exists": exists,
        "will_create": not exists,
        "existing_tables": existing_tables,
        "suggested_alternative": suggested_alt,
        "preview_text": f"Target database: {sanitized} {status_label}",
        "server_check_error": server_check_error,
    }


def create_empty_target_database(
    target_cfg: ConnectionConfig,
    resolved_name: str,
) -> dict[str, Any]:
    """Create a missing target database for Mode 1 migrations (without dropping anything)."""
    dialect = (target_cfg.db_type or "").strip().lower()
    if dialect == "oracle":
        return {
            "ok": False,
            "status": "unsupported",
            "message": "Cannot create Oracle database automatically. Ask your DBA for a service or schema.",
        }
    if dialect == "sqlite":
        try:
            db_path = Path(resolved_name).resolve()
            if db_path.exists():
                return {
                    "ok": True,
                    "status": "exists",
                    "created": False,
                    "database": str(db_path),
                    "config": ConnectionConfig(db_type="sqlite", database=str(db_path)),
                }
            db_path.parent.mkdir(parents=True, exist_ok=True)
            cfg = ConnectionConfig(db_type="sqlite", database=str(db_path))
            with get_adapter(cfg):
                pass
            return {
                "ok": True,
                "status": "created",
                "created": True,
                "database": str(db_path),
                "config": cfg,
            }
        except Exception as exc:
            safe_err = _sanitize_msg(str(exc), target_cfg.password)
            return {
                "ok": False,
                "status": "permission_denied" if is_permission_error(exc) else "error",
                "message": (
                    "Your user cannot create databases on this server. Ask your admin or enter an existing database name."
                    if is_permission_error(exc)
                    else safe_err
                ),
            }

    sanitized, _, _ = sanitize_database_name_for_dialect(dialect, resolved_name)
    engine = None
    try:
        engine = _admin_engine(target_cfg, use_maintenance_db=True)
        with engine.connect() as conn:
            if _database_exists(conn, dialect, sanitized):
                return {
                    "ok": True,
                    "status": "exists",
                    "created": False,
                    "database": sanitized,
                    "config": ConnectionConfig(
                        db_type=dialect,
                        host=target_cfg.host,
                        port=target_cfg.port,
                        user=target_cfg.user,
                        password=target_cfg.password,
                        database=sanitized,
                        extra=dict(target_cfg.extra),
                    ),
                }
            new_cfg = _create_server_database(conn, dialect, sanitized, target_cfg)
            return {
                "ok": True,
                "status": "created",
                "created": True,
                "database": sanitized,
                "config": new_cfg,
            }
    except Exception as exc:
        safe_err = _sanitize_msg(str(exc), target_cfg.password)
        if is_permission_error(exc):
            return {
                "ok": False,
                "status": "permission_denied",
                "message": (
                    "Your user cannot create databases on this server. "
                    "Ask your admin or enter an existing database name."
                ),
            }
        return {"ok": False, "status": "error", "message": safe_err}
    finally:
        if engine is not None:
            engine.dispose()


def test_target_connection_optional_db(
    cfg: ConnectionConfig,
    target_folder: str | None = None,
) -> dict[str, Any]:
    """Test a target connection when the target database name may be empty or not yet created."""
    dialect = (cfg.db_type or "").strip().lower()
    db_name = (cfg.database or "").strip()

    if dialect == "sqlite":
        if not db_name:
            folder = (target_folder or "").strip() or DEFAULT_TARGET_DATA_DIR
            return {
                "ok": True,
                "tables": [],
                "database_exists": False,
                "needs_create_confirmation": True,
                "fingerprint": None,
                "message": (
                    f"Target folder '{folder}' ready. Leave database name empty to use "
                    "the source database name."
                ),
            }
        db_path = Path(db_name).resolve()
        if db_path.exists():
            with get_adapter(ConnectionConfig(db_type="sqlite", database=str(db_path))) as adapter:
                tables = adapter.list_tables()
            return {
                "ok": True,
                "tables": tables,
                "database_exists": True,
                "needs_create_confirmation": False,
                "fingerprint": None,
                "message": f"Connected to SQLite target ({len(tables)} table(s) found).",
            }
        return {
            "ok": True,
            "tables": [],
            "database_exists": False,
            "needs_create_confirmation": True,
            "fingerprint": None,
            "message": f"SQLite file '{db_path}' does not exist yet and will be created after confirmation.",
        }

    if dialect == "oracle":
        service = db_name or (cfg.extra.get("service_name") or "").strip()
        if not service:
            return {
                "ok": False,
                "tables": [],
                "database_exists": False,
                "needs_create_confirmation": False,
                "fingerprint": None,
                "message": "Cannot create Oracle database automatically. Ask your DBA for a service or schema.",
            }
        with get_adapter(cfg) as adapter:
            tables = adapter.list_tables()
        return {
            "ok": True,
            "tables": tables,
            "database_exists": True,
            "needs_create_confirmation": False,
            "fingerprint": fetch_server_fingerprint(cfg),
            "message": f"Connected to Oracle service '{service}' ({len(tables)} table(s) found).",
        }

    # Server dialects (MySQL, MariaDB, PostgreSQL, SQL Server)
    if db_name:
        try:
            with get_adapter(cfg) as adapter:
                tables = adapter.list_tables()
            fp = fetch_server_fingerprint(cfg)
            return {
                "ok": True,
                "tables": tables,
                "database_exists": True,
                "needs_create_confirmation": False,
                "fingerprint": fp,
                "message": f"Connected to {dialect} database '{db_name}' ({len(tables)} table(s) found).",
            }
        except Exception as direct_exc:
            # Verify whether the server itself is reachable and database simply does not exist yet
            engine = None
            try:
                engine = _admin_engine(cfg, use_maintenance_db=True)
                with engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                    exists = _database_exists(conn, dialect, db_name)
                if not exists:
                    fp = fetch_server_fingerprint(cfg)
                    return {
                        "ok": True,
                        "tables": [],
                        "database_exists": False,
                        "needs_create_confirmation": True,
                        "fingerprint": fp,
                        "message": (
                            f"Connected to {dialect} server. Database '{db_name}' does not exist "
                            "on the target server yet."
                        ),
                    }
            except SSRFBlockedError:
                raise
            except Exception:
                pass
            finally:
                if engine is not None:
                    engine.dispose()
            raise direct_exc

    # Target database name is empty: test server-level connection using maintenance DB
    engine = None
    try:
        engine = _admin_engine(cfg, use_maintenance_db=True)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        fp = fetch_server_fingerprint(cfg)
        return {
            "ok": True,
            "tables": [],
            "database_exists": False,
            "needs_create_confirmation": True,
            "fingerprint": fp,
            "message": (
                f"Connected to {dialect} server. Leave target database empty to create a database "
                "named after the source."
            ),
        }
    finally:
        if engine is not None:
            engine.dispose()


def provision_sample_database(
    server_cfg: ConnectionConfig,
    new_db_name: str = DEFAULT_SAMPLE_DB_NAME,
    replace_existing: bool = False,
    seed_sample_data: bool = True,
) -> dict[str, Any]:
    """Create a new database (seeded source or empty target) on the user's server.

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
            target_cfg = ConnectionConfig(db_type="sqlite", database=str(db_path))
            if seed_sample_data:
                tables = seed_rich_sample_database(
                    target_cfg, include_demo_anomalies=False, include_problematic=True
                )
                msg = f"Created sample SQLite source database '{db_path}' with {len(tables)} tables."
            else:
                with get_adapter(target_cfg):
                    tables = []
                msg = f"Created empty SQLite target database '{db_path}'."
            return {
                "ok": True,
                "status": "created",
                "database": str(db_path),
                "tables": tables,
                "seeded_config": target_cfg,
                "message": msg,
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

            new_cfg = _create_server_database(conn, dialect, resolved_name, server_cfg)

        if seed_sample_data:
            tables = seed_rich_sample_database(
                new_cfg, include_demo_anomalies=False, include_problematic=True
            )
            msg = f"Created sample source database '{resolved_name}' on {dialect} with {len(tables)} tables."
        else:
            tables = []
            msg = f"Created empty target database '{resolved_name}' on {dialect}."

        return {
            "ok": True,
            "status": "created",
            "database": resolved_name,
            "tables": tables,
            "seeded_config": new_cfg,
            "message": msg,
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


def inspect_database_tables(cfg: ConnectionConfig) -> list[dict[str, Any]]:
    """Return [{table_name, row_count}, ...] for a database using its adapter."""
    with get_adapter(cfg) as adapter:
        tables = sorted(adapter.list_tables())
        rows: list[dict[str, Any]] = []
        for tbl in tables:
            try:
                cnt = adapter.count_rows(tbl)
            except Exception:
                cnt = None
            rows.append({"table_name": tbl, "row_count": cnt})
        return rows


# ---------------------------------------------------------------------------
# Manual verification & sample SQL export helpers
# ---------------------------------------------------------------------------


def _quote_ident_for_dialect(dialect: str, ident: str) -> str:
    d = (dialect or "sqlite").lower()
    if d in {"mysql", "mariadb"}:
        return f"`{ident.replace('`', '``')}`"
    if d in {"mssql", "sqlserver"}:
        return f"[{ident.replace(']', ']]')}]"
    return f'"{ident.replace(chr(34), chr(34) * 2)}"'


def _list_tables_sql(dialect: str) -> str:
    d = (dialect or "sqlite").lower()
    if d == "sqlite":
        return "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name;"
    if d in {"mysql", "mariadb"}:
        return "SHOW TABLES;"
    if d in {"postgres", "postgresql"}:
        return (
            "-- In psql you can also run: \\dt\n"
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name;"
        )
    if d in {"mssql", "sqlserver"}:
        return (
            "SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME;"
        )
    if d == "oracle":
        return "SELECT table_name FROM user_tables ORDER BY table_name;"
    return "SELECT table_name FROM information_schema.tables ORDER BY table_name;"


def _sample_select_sql(dialect: str, table_name: str) -> str:
    q = _quote_ident_for_dialect(dialect, table_name)
    d = (dialect or "sqlite").lower()
    if d in {"mssql", "sqlserver"}:
        return f"SELECT TOP 10 * FROM {q};"
    if d == "oracle":
        return f"SELECT * FROM {q} FETCH FIRST 10 ROWS ONLY;"
    return f"SELECT * FROM {q} LIMIT 10;"


def _tool_instructions(dialect: str, db_label: str, resolved_path: str | None) -> str:
    d = (dialect or "sqlite").lower()
    if d == "sqlite":
        path_hint = resolved_path or db_label
        return (
            f"Open DB Browser for SQLite (or DBeaver / sqlite3 CLI) and open the file:\n"
            f"  {path_hint}"
        )
    if d in {"mysql", "mariadb"}:
        return f"Open MySQL Workbench or DBeaver, connect to your MySQL server, and select schema `{db_label}` (e.g. `USE `{db_label}`;`)."
    if d in {"postgres", "postgresql"}:
        return f"Open pgAdmin, DBeaver, or `psql`, connect to database `{db_label}`, and open a Query Tool."
    if d in {"mssql", "sqlserver"}:
        return f"Open SQL Server Management Studio (SSMS) or DBeaver, connect to your server, and select database `{db_label}`."
    if d == "oracle":
        return f"Open Oracle SQL Developer or DBeaver and connect using Service name `{db_label}`."
    return f"Open your SQL client and connect to `{db_label}`."


def _build_side_verification_sql(dialect: str, db_label: str, tables: list[str]) -> str:
    lines = [
        f"-- Verification SQL for {dialect.upper()} ({db_label})",
        "-- 1. List tables",
        _list_tables_sql(dialect),
        "",
        "-- 2. Check row counts for each table",
    ]
    for tbl in tables:
        qt = _quote_ident_for_dialect(dialect, tbl)
        lines.append(f"SELECT COUNT(*) FROM {qt};")
    sample_tbl = next((t for t in tables if t not in {"empty_audit_log", "problematic_records"}), tables[0] if tables else "employees")
    lines.extend(
        [
            "",
            f"-- 3. Inspect sample rows from {sample_tbl}",
            _sample_select_sql(dialect, sample_tbl),
        ]
    )
    return "\n".join(lines)


def _describe_connection_public(cfg: ConnectionConfig) -> dict[str, Any]:
    resolved_path = None
    if cfg.db_type == "sqlite" and cfg.database and cfg.database != ":memory:":
        resolved_path = str(Path(cfg.database).resolve())
    return {
        "db_type": cfg.db_type,
        "host": cfg.host or ("local" if cfg.db_type == "sqlite" else ""),
        "port": cfg.port,
        "user": cfg.user,
        "database": cfg.database,
        "resolved_path": resolved_path,
    }


def build_manual_check_info(
    src_cfg: ConnectionConfig,
    tgt_cfg: ConnectionConfig,
    tables: list[str],
) -> dict[str, Any]:
    """Build connection metadata, tool instructions, and copyable SQL for manual verification."""
    src_info = _describe_connection_public(src_cfg)
    tgt_info = _describe_connection_public(tgt_cfg)
    table_list = tables or [
        "departments",
        "employees",
        "projects",
        "assignments",
        "activity_logs",
        "empty_audit_log",
        "special_chars_notes",
        "order",
    ]

    src_sql = _build_side_verification_sql(src_cfg.db_type, src_cfg.database, table_list)
    tgt_sql = _build_side_verification_sql(tgt_cfg.db_type, tgt_cfg.database, table_list)

    combined_sql = "\n\n".join(
        [
            "-- =============================================================",
            "-- Manual Migration Verification Queries",
            "-- =============================================================",
            "",
            "-- [SOURCE DATABASE]",
            src_sql,
            "",
            "-- [TARGET DATABASE]",
            tgt_sql,
            "",
        ]
    )

    return {
        "source": src_info,
        "target": tgt_info,
        "tables": table_list,
        "source_instructions": _tool_instructions(
            src_cfg.db_type, src_cfg.database, src_info["resolved_path"]
        ),
        "target_instructions": _tool_instructions(
            tgt_cfg.db_type, tgt_cfg.database, tgt_info["resolved_path"]
        ),
        "source_sql": src_sql,
        "target_sql": tgt_sql,
        "combined_sql": combined_sql,
    }


def generate_sample_data_sql(dialect: str = "sqlite") -> str:
    """Generate a portable SQL script representing the sample schema and representative seed rows."""
    d = (dialect or "sqlite").lower()
    q = lambda ident: _quote_ident_for_dialect(d, ident)

    bool_true = "TRUE" if d in {"postgres", "postgresql"} else "1"
    bool_false = "FALSE" if d in {"postgres", "postgresql"} else "0"
    dt_type = "TIMESTAMP" if d in {"postgres", "postgresql", "oracle"} else ("DATETIME2" if d in {"mssql", "sqlserver"} else "DATETIME")
    str_type = "NVARCHAR" if d in {"mssql", "sqlserver"} else ("VARCHAR2" if d == "oracle" else "VARCHAR")

    dt_lit = lambda s: f"TIMESTAMP '{s}'" if d == "oracle" else f"'{s}'"
    date_lit = lambda s: f"DATE '{s}'" if d == "oracle" else f"'{s}'"

    lines = [
        f"-- Sample Migration Dataset Script (dialect: {d})",
        "-- Representative DDL & seed INSERTs for manual inspection or import.",
        "",
        f"CREATE TABLE {q('departments')} (",
        f"  {q('dept_id')} INTEGER PRIMARY KEY,",
        f"  {q('dept_name')} {str_type}(100) NOT NULL,",
        f"  {q('is_active')} {'NUMBER(1)' if d == 'oracle' else ('BIT' if d in {'mssql', 'sqlserver'} else 'BOOLEAN')} NOT NULL",
        ");",
        "",
        f"CREATE TABLE {q('employees')} (",
        f"  {q('emp_id')} INTEGER PRIMARY KEY,",
        f"  {q('dept_id')} INTEGER REFERENCES {q('departments')}({q('dept_id')}),",
        f"  {q('full_name')} {str_type}(150) NOT NULL,",
        f"  {q('email')} {str_type}(150),",
        f"  {q('salary')} NUMERIC(12, 2),",
        f"  {q('hire_date')} DATE NOT NULL,",
        f"  {q('is_remote')} {'NUMBER(1)' if d == 'oracle' else ('BIT' if d in {'mssql', 'sqlserver'} else 'BOOLEAN')} NOT NULL",
        ");",
        "",
        f"CREATE TABLE {q('projects')} (",
        f"  {q('project_id')} INTEGER PRIMARY KEY,",
        f"  {q('title')} {str_type}(120) NOT NULL,",
        f"  {q('budget')} FLOAT NOT NULL,",
        f"  {q('created_at')} {dt_type} NOT NULL",
        ");",
        "",
        f"CREATE TABLE {q('assignments')} (",
        f"  {q('emp_id')} INTEGER REFERENCES {q('employees')}({q('emp_id')}),",
        f"  {q('project_id')} INTEGER REFERENCES {q('projects')}({q('project_id')}),",
        f"  {q('hours_allocated')} INTEGER NOT NULL,",
        f"  PRIMARY KEY ({q('emp_id')}, {q('project_id')})",
        ");",
        "",
        f"CREATE TABLE {q('empty_audit_log')} (",
        f"  {q('log_id')} INTEGER PRIMARY KEY,",
        f"  {q('event_name')} {str_type}(100) NOT NULL,",
        f"  {q('logged_at')} {dt_type} NOT NULL",
        ");",
        "",
        f"CREATE TABLE {q('special_chars_notes')} (",
        f"  {q('note_id')} INTEGER PRIMARY KEY,",
        f"  {q('author')} {str_type}(80) NOT NULL,",
        f"  {q('content')} {'CLOB' if d == 'oracle' else 'TEXT'}",
        ");",
        "",
        f"CREATE TABLE {q('order')} (",
        f"  {q('id')} INTEGER PRIMARY KEY,",
        f"  {q('select')} {str_type}(60) NOT NULL,",
        f"  {q('group')} {str_type}(60),",
        f"  {q('user')} {str_type}(60) NOT NULL",
        ");",
        "",
        f"INSERT INTO {q('departments')} ({q('dept_id')}, {q('dept_name')}, {q('is_active')}) VALUES (1, 'Engineering', {bool_true});",
        f"INSERT INTO {q('departments')} ({q('dept_id')}, {q('dept_name')}, {q('is_active')}) VALUES (2, 'Data Science', {bool_true});",
        f"INSERT INTO {q('departments')} ({q('dept_id')}, {q('dept_name')}, {q('is_active')}) VALUES (3, 'Operations', {bool_false});",
        "",
        f"INSERT INTO {q('employees')} ({q('emp_id')}, {q('dept_id')}, {q('full_name')}, {q('email')}, {q('salary')}, {q('hire_date')}, {q('is_remote')}) VALUES (1, 1, 'Employee 0001', 'emp0001@example.com', 66250.50, {date_lit('2020-01-18')}, {bool_false});",
        f"INSERT INTO {q('employees')} ({q('emp_id')}, {q('dept_id')}, {q('full_name')}, {q('email')}, {q('salary')}, {q('hire_date')}, {q('is_remote')}) VALUES (2, 2, 'Employee 0002', NULL, 67500.50, {date_lit('2020-01-21')}, {bool_true});",
        f"INSERT INTO {q('employees')} ({q('emp_id')}, {q('dept_id')}, {q('full_name')}, {q('email')}, {q('salary')}, {q('hire_date')}, {q('is_remote')}) VALUES (25, NULL, 'Employee 0025', 'emp0025@example.com', 96250.50, {date_lit('2020-04-01')}, {bool_false});",
        "",
        f"INSERT INTO {q('projects')} ({q('project_id')}, {q('title')}, {q('budget')}, {q('created_at')}) VALUES (1, 'Migration Initiative #01', 53750.75, {dt_lit('2024-01-06 09:07:00')});",
        f"INSERT INTO {q('assignments')} ({q('emp_id')}, {q('project_id')}, {q('hours_allocated')}) VALUES (1, 2, 11);",
        "",
        f"INSERT INTO {q('special_chars_notes')} ({q('note_id')}, {q('author')}, {q('content')}) VALUES (1, 'José García', 'Line 1: ''single quotes'' & \"double quotes\"');",
        f"INSERT INTO {q('special_chars_notes')} ({q('note_id')}, {q('author')}, {q('content')}) VALUES (3, 'NullNote', NULL);",
        "",
        f"INSERT INTO {q('order')} ({q('id')}, {q('select')}, {q('group')}, {q('user')}) VALUES (1, 'priority', 'group_1', 'user_1');",
        f"INSERT INTO {q('order')} ({q('id')}, {q('select')}, {q('group')}, {q('user')}) VALUES (2, 'standard', NULL, 'user_2');",
        "",
    ]
    return "\n".join(lines)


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
