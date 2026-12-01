"""Sample source database seeder with 9 tables covering edge cases."""

from __future__ import annotations

import argparse
import logging
import os
from datetime import date, datetime
from decimal import Decimal

from dotenv import load_dotenv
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
    text,
)

from adapters import get_adapter
from adapters.base import ConnectionConfig

logger = logging.getLogger(__name__)


def seed_database(config: ConnectionConfig, include_problematic: bool = True) -> list[str]:
    """Populate a source database with 9 sample tables and edge-case data."""
    adapter = get_adapter(config)
    adapter.connect()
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

    large_blobs = Table(
        "large_blobs",
        metadata,
        Column("blob_id", Integer, primary_key=True),
        Column("label", String(80), nullable=False),
        Column("long_text", Text, nullable=False),
        Column("payload", LargeBinary, nullable=False),
    )

    # Reserved-word table and column names
    reserved_order = Table(
        "order",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("select", String(60), nullable=False),
        Column("group", String(60), nullable=True),
        Column("user", String(60), nullable=False),
    )

    # Drop in reverse dependency order if re-seeding
    for tbl in reversed(metadata.sorted_tables):
        tbl.drop(engine, checkfirst=True)
    if adapter.table_exists("problematic_records"):
        adapter.drop_table("problematic_records")

    metadata.create_all(engine)

    with engine.begin() as conn:
        conn.execute(
            departments.insert(),
            [
                {"dept_id": 1, "dept_name": "Engineering", "is_active": True},
                {"dept_id": 2, "dept_name": "Data Science", "is_active": True},
                {"dept_id": 3, "dept_name": "Operations", "is_active": False},
            ],
        )

        conn.execute(
            employees.insert(),
            [
                {
                    "emp_id": 101,
                    "dept_id": 1,
                    "full_name": "Alice Johnson",
                    "email": "alice@example.com",
                    "salary": Decimal("125000.50"),
                    "hire_date": date(2022, 3, 15),
                    "is_remote": True,
                },
                {
                    "emp_id": 102,
                    "dept_id": 2,
                    "full_name": "Bob Smith",
                    "email": None,  # NULL edge case
                    "salary": Decimal("98500.00"),
                    "hire_date": date(2023, 7, 1),
                    "is_remote": False,
                },
                {
                    "emp_id": 103,
                    "dept_id": None,  # NULL FK edge case
                    "full_name": "Charlie Lee",
                    "email": "charlie@example.com",
                    "salary": None,  # NULL numeric edge case
                    "hire_date": date(2024, 1, 10),
                    "is_remote": True,
                },
            ],
        )

        conn.execute(
            projects.insert(),
            [
                {
                    "project_id": 10,
                    "title": "Cloud Migration",
                    "budget": 250000.75,
                    "created_at": datetime(2025, 1, 5, 9, 30, 0),
                },
                {
                    "project_id": 20,
                    "title": "ML Pipeline",
                    "budget": 120500.25,
                    "created_at": datetime(2025, 2, 14, 14, 45, 0),
                },
            ],
        )

        conn.execute(
            assignments.insert(),
            [
                {"emp_id": 101, "project_id": 10, "hours_allocated": 30},
                {"emp_id": 102, "project_id": 20, "hours_allocated": 40},
                {"emp_id": 101, "project_id": 20, "hours_allocated": 10},
            ],
        )

        conn.execute(
            special_chars_notes.insert(),
            [
                {
                    "note_id": 1,
                    "author": "José García",
                    "content": "Line 1: 'single quotes' & \"double quotes\"\nLine 2: 🚀 Unicode & café",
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
            ],
        )

        conn.execute(
            large_blobs.insert(),
            [
                {
                    "blob_id": 1,
                    "label": "large_payload_1",
                    "long_text": "A" * 8000,
                    "payload": b"\x00\x01\x02\xff\xfe\xfd" * 500,
                },
                {
                    "blob_id": 2,
                    "label": "large_payload_2",
                    "long_text": "XYZ-" * 2000,
                    "payload": bytes(range(256)) * 10,
                },
            ],
        )

        conn.execute(
            reserved_order.insert(),
            [
                {"id": 1, "select": "priority", "group": "alpha", "user": "admin"},
                {"id": 2, "select": "standard", "group": None, "user": "guest"},
            ],
        )

    created_tables = [t.name for t in metadata.tables.values()]

    if include_problematic:
        # Intentionally problematic table:
        # On SQLite, dynamic typing allows inserting a non-numeric string into a NUMERIC column,
        # which causes strict targets (MySQL/Postgres/MSSQL) or numeric aggregate checks to fail.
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
                    "INSERT INTO problematic_records (id, amount, description) "
                    "VALUES (1, 100.50, 'valid row'), "
                    "(2, 'INVALID_NUMBER', 'intentionally corrupt numeric value')"
                )
            )
        created_tables.append("problematic_records")

    adapter.disconnect()
    logger.info("Seeded %d tables: %s", len(created_tables), created_tables)
    return created_tables


def _config_from_env() -> ConnectionConfig:
    load_dotenv()
    port_str = os.getenv("SOURCE_PORT", "").strip()
    return ConnectionConfig(
        db_type=os.getenv("SOURCE_DB_TYPE", "sqlite"),
        host=os.getenv("SOURCE_HOST", "localhost"),
        port=int(port_str) if port_str else None,
        user=os.getenv("SOURCE_USER", ""),
        password=os.getenv("SOURCE_PASSWORD", ""),
        database=os.getenv("SOURCE_DATABASE", "./sample_source.db"),
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Seed sample source database.")
    parser.add_argument(
        "--no-problematic",
        action="store_true",
        help="Skip creating the intentionally problematic table.",
    )
    args = parser.parse_args()
    cfg = _config_from_env()
    tables = seed_database(cfg, include_problematic=not args.no_problematic)
    print(f"Seeded {len(tables)} tables into {cfg.db_type} ({cfg.database}): {tables}")
