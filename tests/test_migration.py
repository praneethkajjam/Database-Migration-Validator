"""Pytest suite for type mapping, migration engine, validation, and DB pair tests."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from adapters import get_adapter
from adapters.base import ConnectionConfig
from migrate import MigrationEngine
from seed_data import seed_database
from type_mapper import NeutralType, TypeMapper
from validate import STATUS_CORRECT, STATUS_FAILED, STATUS_PARTIAL, MigrationValidator


# ---------------------------------------------------------------------------
# Unit tests: TypeMapper
# ---------------------------------------------------------------------------


def test_type_mapper_boolean_across_dialects() -> None:
    neutral, params = TypeMapper.to_neutral("TINYINT(1)", "mysql")
    assert neutral == NeutralType.BOOLEAN
    mssql_type = TypeMapper.to_sqlalchemy_type(neutral, "mssql", params)
    assert "BIT" in str(mssql_type).upper()


def test_type_mapper_oracle_number_to_postgres_numeric() -> None:
    neutral, params = TypeMapper.to_neutral("NUMBER(12, 2)", "oracle")
    assert neutral == NeutralType.DECIMAL
    pg_type = TypeMapper.to_sqlalchemy_type(neutral, "postgres", params)
    assert "NUMERIC" in str(pg_type).upper()


def test_type_mapper_datetime_to_timestamp() -> None:
    neutral, params = TypeMapper.to_neutral("DATETIME", "mysql")
    assert neutral == NeutralType.DATETIME
    pg_type = TypeMapper.to_sqlalchemy_type(neutral, "postgres", params)
    assert "TIMESTAMP" in str(pg_type).upper()


# ---------------------------------------------------------------------------
# End-to-end SQLite -> SQLite migration & validation
# ---------------------------------------------------------------------------


def test_sqlite_to_sqlite_migration_and_validation(tmp_path: Path) -> None:
    src_db = tmp_path / "source.db"
    tgt_db = tmp_path / "target.db"
    results_json = tmp_path / "migration_results.json"

    src_cfg = ConnectionConfig(db_type="sqlite", database=str(src_db))
    tgt_cfg = ConnectionConfig(db_type="sqlite", database=str(tgt_db))

    seeded = seed_database(src_cfg, include_problematic=True)
    assert len(seeded) == 9

    with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
        engine = MigrationEngine(src, tgt, batch_size=2, results_path=results_json)
        mig_results = engine.migrate()

        assert results_json.exists()
        saved = json.loads(results_json.read_text(encoding="utf-8"))
        assert len(saved["results"]) == 9

        # Verify migration_log table exists on target
        assert tgt.table_exists("migration_log")

        validator = MigrationValidator(src, tgt, sample_size=100)
        val_results = validator.validate_all()

    by_name = {r.table_name: r for r in val_results}
    clean_tables = [
        "departments",
        "employees",
        "projects",
        "assignments",
        "empty_audit_log",
        "special_chars_notes",
        "large_blobs",
        "order",
    ]
    for tbl in clean_tables:
        assert by_name[tbl].status == STATUS_CORRECT, f"{tbl}: {by_name[tbl].error_message}"

    # Problematic table has a non-numeric string in a NUMERIC column, so validation flags it
    assert by_name["problematic_records"].status in {STATUS_PARTIAL, STATUS_FAILED}


def test_selected_tables_and_retry_failed(tmp_path: Path) -> None:
    src_db = tmp_path / "source.db"
    tgt_db = tmp_path / "target.db"
    results_json = tmp_path / "migration_results.json"

    src_cfg = ConnectionConfig(db_type="sqlite", database=str(src_db))
    tgt_cfg = ConnectionConfig(db_type="sqlite", database=str(tgt_db))
    seed_database(src_cfg, include_problematic=False)

    with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
        engine = MigrationEngine(src, tgt, results_path=results_json)
        partial = engine.migrate(selected_tables=["departments", "projects"])
        assert {r.table_name for r in partial} == {"departments", "projects"}

        # Simulate a failed entry in migration_results.json and test retry_failed_only
        payload = json.loads(results_json.read_text(encoding="utf-8"))
        payload["results"].append({"table_name": "order", "status": "FAILED"})
        results_json.write_text(json.dumps(payload), encoding="utf-8")

        retried = engine.migrate(retry_failed_only=True)
        assert [r.table_name for r in retried] == ["order"]
        assert retried[0].status == "SUCCESS"


# ---------------------------------------------------------------------------
# Live cross-database pair tests (MySQL->Postgres, Postgres->MSSQL, SQLite->MySQL)
# ---------------------------------------------------------------------------


def _mysql_cfg() -> ConnectionConfig:
    return ConnectionConfig(
        db_type="mysql",
        host=os.getenv("TEST_MYSQL_HOST", "localhost"),
        port=int(os.getenv("TEST_MYSQL_PORT", "3306")),
        user=os.getenv("TEST_MYSQL_USER", "migrator"),
        password=os.getenv("TEST_MYSQL_PASSWORD", "migrator_pass"),
        database=os.getenv("TEST_MYSQL_DB", "migrator_db"),
    )


def _postgres_cfg() -> ConnectionConfig:
    return ConnectionConfig(
        db_type="postgres",
        host=os.getenv("TEST_PG_HOST", "localhost"),
        port=int(os.getenv("TEST_PG_PORT", "5432")),
        user=os.getenv("TEST_PG_USER", "migrator"),
        password=os.getenv("TEST_PG_PASSWORD", "migrator_pass"),
        database=os.getenv("TEST_PG_DB", "migrator_db"),
    )


def _mssql_cfg() -> ConnectionConfig:
    return ConnectionConfig(
        db_type="mssql",
        host=os.getenv("TEST_MSSQL_HOST", "localhost"),
        port=int(os.getenv("TEST_MSSQL_PORT", "1433")),
        user=os.getenv("TEST_MSSQL_USER", "sa"),
        password=os.getenv("TEST_MSSQL_PASSWORD", "Migrator!Pass2024"),
        database=os.getenv("TEST_MSSQL_DB", "master"),
    )


def _require_reachable(cfg: ConnectionConfig) -> None:
    try:
        with get_adapter(cfg) as adapter:
            ok, msg = adapter.test_connection()
            if not ok:
                pytest.skip(f"{cfg.db_type} server not reachable: {msg}")
    except Exception as exc:
        pytest.skip(f"{cfg.db_type} server not reachable: {exc}")


@pytest.mark.parametrize(
    "pair_name,src_fn,tgt_fn",
    [
        ("mysql_to_postgres", _mysql_cfg, _postgres_cfg),
        ("postgres_to_mssql", _postgres_cfg, _mssql_cfg),
        ("sqlite_to_mysql", None, _mysql_cfg),
    ],
)
def test_cross_database_pairs(
    pair_name: str,
    src_fn,
    tgt_fn,
    tmp_path: Path,
) -> None:
    src_cfg = (
        ConnectionConfig(db_type="sqlite", database=str(tmp_path / "src.db"))
        if src_fn is None
        else src_fn()
    )
    tgt_cfg = tgt_fn()

    if src_fn is not None:
        _require_reachable(src_cfg)
    _require_reachable(tgt_cfg)

    seed_database(src_cfg, include_problematic=False)
    results_json = tmp_path / f"{pair_name}_results.json"

    with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
        engine = MigrationEngine(src, tgt, batch_size=500, results_path=results_json)
        mig_results = engine.migrate()
        assert all(r.status == "SUCCESS" for r in mig_results)

        validator = MigrationValidator(src, tgt, sample_size=100)
        val_results = validator.validate_all()
        assert all(r.status == STATUS_CORRECT for r in val_results)
