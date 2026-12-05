"""Pytest suite for Streamlit UI modes, read-only validation, Mode 2, and manual SQL checks."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from adapters import get_adapter  # noqa: E402
from adapters.base import ConnectionConfig  # noqa: E402
from sample_provisioner import (  # noqa: E402
    DEMO_FAILED_EXPLANATION,
    build_manual_check_info,
    drop_demo_database,
    generate_sample_data_sql,
    inspect_database_tables,
    is_permission_error,
    provision_sample_database,
    run_read_only_validation,
)
from seed_data import seed_database  # noqa: E402
from validate import STATUS_CORRECT, STATUS_FAILED, STATUS_PARTIAL  # noqa: E402


def test_streamlit_landing_page_and_mode1_no_demo_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception

    titles = [t.value for t in at.title]
    assert "Choose your setup" in titles
    subheaders = [s.value for s in at.subheader]
    assert "I have my own database" in subheaders
    assert "I have a database server but no data" in subheaders

    # Click Mode 1 ("Connect own databases")
    at.button(key="landing_mode1").click().run()
    assert not at.exception
    assert at.session_state["app_mode"] == "mode1"

    # Change mode button is visible
    assert at.button(key="top_change_mode") is not None

    # Mode 1 dropdowns must start on "Select database type" with no pre-filled demo defaults
    assert at.selectbox(key="SOURCE_db_type").value == "Select database type"
    assert at.selectbox(key="TARGET_db_type").value == "Select database type"
    assert at.session_state["SOURCE_database_sqlite"] == ""
    assert at.session_state["TARGET_database_sqlite"] == ""
    assert at.session_state["SOURCE_host"] == ""
    assert at.session_state["TARGET_host"] == ""

    # Both Test Connection buttons and Validate only button start disabled
    assert at.button(key="btn_test_SOURCE").disabled is True
    assert at.button(key="btn_test_TARGET").disabled is True
    validate_btn = next(
        b for b in at.sidebar.button if "Validate only (no changes)" in b.label
    )
    assert validate_btn.disabled is True
    assert any(
        "Use this to check data that was already migrated, by this app or by another tool." in c.value
        for c in at.sidebar.caption
    )


def test_streamlit_mode3_demo_end_to_end_and_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=60).run()
    at.button(key="landing_start_demo").click().run()
    assert not at.exception

    assert at.session_state["app_mode"] == "demo"
    assert at.session_state["run_mode"] == "migrated_and_validated"
    assert at.session_state["run_id"]
    assert at.session_state["generated_at"]
    assert (tmp_path / "demo_data" / "demo_source.db").exists()
    assert (tmp_path / "demo_data" / "demo_target.db").exists()

    val_results = at.session_state["validation_results"]
    assert 8 <= len(val_results) <= 10
    assert any(r.status == STATUS_CORRECT for r in val_results)
    assert any(r.status == STATUS_PARTIAL for r in val_results)
    assert any(r.status == STATUS_FAILED for r in val_results)

    total_rows = sum(r.source_rows for r in val_results)
    assert 1000 <= total_rows <= 10000

    # Manual check info has full demo_data/ file paths and explanation is present
    info_texts = [el.value for el in at.info]
    assert any("Migrated and validated" in t for t in info_texts)
    assert any(DEMO_FAILED_EXPLANATION in t for t in info_texts)

    # Reset demo deletes and recreates demo_data/ files
    target_file = tmp_path / "demo_data" / "demo_target.db"
    old_mtime = target_file.stat().st_mtime_ns
    at.button(key="top_reset_demo").click().run()
    assert not at.exception
    assert target_file.exists()
    assert target_file.stat().st_mtime_ns != old_mtime


def test_read_only_validation_and_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    src_db = tmp_path / "ro_src.db"
    tgt_db = tmp_path / "ro_tgt.db"

    with sqlite3.connect(src_db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES (1, 'alpha'), (2, 'beta')")
        conn.execute("CREATE TABLE missing_tbl (id INTEGER PRIMARY KEY, note TEXT)")
        conn.execute("INSERT INTO missing_tbl VALUES (1, 'only in source')")
        conn.commit()

    with sqlite3.connect(tgt_db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES (1, 'alpha'), (2, 'beta')")
        conn.execute("CREATE TABLE extra_only_tbl (id INTEGER PRIMARY KEY, tag TEXT)")
        conn.execute("INSERT INTO extra_only_tbl VALUES (10, 'extra')")
        conn.commit()

    src_sha = hashlib.sha256(src_db.read_bytes()).hexdigest()
    tgt_sha = hashlib.sha256(tgt_db.read_bytes()).hexdigest()

    src_cfg = ConnectionConfig(db_type="sqlite", database=str(src_db))
    tgt_cfg = ConnectionConfig(db_type="sqlite", database=str(tgt_db))

    # Non-existent SQLite target raises FileNotFoundError without creating a file
    missing_file = tmp_path / "never_created.db"
    with pytest.raises(FileNotFoundError):
        run_read_only_validation(
            src_cfg,
            ConnectionConfig(db_type="sqlite", database=str(missing_file)),
        )
    assert not missing_file.exists()

    val_results, extra_tables = run_read_only_validation(src_cfg, tgt_cfg)

    # Strictly read-only: zero writes to source, target, or migration_results.json
    assert hashlib.sha256(src_db.read_bytes()).hexdigest() == src_sha
    assert hashlib.sha256(tgt_db.read_bytes()).hexdigest() == tgt_sha
    assert not (tmp_path / "migration_results.json").exists()

    assert extra_tables == ["extra_only_tbl"]
    assert len(val_results) == 2
    by_name = {r.table_name: r for r in val_results}
    assert by_name["items"].status == STATUS_CORRECT
    assert by_name["missing_tbl"].status == STATUS_FAILED
    assert by_name["missing_tbl"].error_message == "Table missing in target"

    # Manual check & sample data SQL generation
    mc = build_manual_check_info(src_cfg, tgt_cfg, [r.table_name for r in val_results])
    assert str(src_db.resolve()) == mc["source"]["resolved_path"]
    assert "SELECT COUNT(*) FROM" in mc["source_sql"]
    assert "LIMIT 10" in mc["target_sql"]
    sample_sql = generate_sample_data_sql("postgres")
    assert "CREATE TABLE" in sample_sql
    assert "INSERT INTO" in sample_sql


def test_mode2_provision_both_databases_and_cleanup_sqlite(tmp_path: Path) -> None:
    assert is_permission_error(RuntimeError("permission denied to create database"))

    existing_db = tmp_path / "user_existing.db"
    seed_database(
        ConnectionConfig(db_type="sqlite", database=str(existing_db)),
        include_problematic=False,
    )

    # Never drop/modify existing database without confirmation
    exists_res = provision_sample_database(
        ConnectionConfig(db_type="sqlite"),
        new_db_name=str(existing_db),
        replace_existing=False,
        seed_sample_data=True,
    )
    assert exists_res["ok"] is False
    assert exists_res["requires_confirmation"] is True
    assert existing_db.exists()

    # Create sample source (10 tables, 1k-10k rows) & empty target (0 tables)
    src_db = tmp_path / "migration_demo_source.db"
    tgt_db = tmp_path / "migration_demo_target.db"

    src_res = provision_sample_database(
        ConnectionConfig(db_type="sqlite"),
        new_db_name=str(src_db),
        replace_existing=False,
        seed_sample_data=True,
    )
    assert src_res["ok"] is True
    assert len(src_res["tables"]) == 10
    assert "problematic_records" in src_res["tables"]

    src_inspected = inspect_database_tables(src_res["seeded_config"])
    total_rows = sum((t["row_count"] or 0) for t in src_inspected)
    assert 1000 <= total_rows <= 10000

    tgt_res = provision_sample_database(
        ConnectionConfig(db_type="sqlite"),
        new_db_name=str(tgt_db),
        replace_existing=False,
        seed_sample_data=False,
    )
    assert tgt_res["ok"] is True
    assert tgt_res["tables"] == []
    assert inspect_database_tables(tgt_res["seeded_config"]) == []

    # Cleanup removes only created demo databases
    ok1, _ = drop_demo_database(ConnectionConfig(db_type="sqlite"), str(src_db))
    ok2, _ = drop_demo_database(ConnectionConfig(db_type="sqlite"), str(tgt_db))
    assert ok1 and ok2
    assert not src_db.exists()
    assert not tgt_db.exists()
    assert existing_db.exists()


def test_mode2_provision_both_databases_docker_postgres() -> None:
    pg_cfg = ConnectionConfig(
        db_type="postgres",
        host=os.getenv("TEST_PG_HOST", "localhost"),
        port=int(os.getenv("TEST_PG_PORT", "5432")),
        user=os.getenv("TEST_PG_USER", "migrator"),
        password=os.getenv("TEST_PG_PASSWORD", "migrator_pass"),
        database=os.getenv("TEST_PG_DB", "postgres"),
    )
    try:
        with get_adapter(pg_cfg) as adapter:
            ok, msg = adapter.test_connection()
            if not ok:
                pytest.skip(f"Docker Postgres not reachable: {msg}")
    except Exception as exc:
        pytest.skip(f"Docker Postgres not reachable: {exc}")

    src_name = "migration_demo_source_st_pytest"
    tgt_name = "migration_demo_target_st_pytest"

    try:
        src_res = provision_sample_database(
            pg_cfg,
            new_db_name=src_name,
            replace_existing=True,
            seed_sample_data=True,
        )
        assert src_res["ok"] is True
        assert len(src_res["tables"]) == 10

        tgt_res = provision_sample_database(
            pg_cfg,
            new_db_name=tgt_name,
            replace_existing=True,
            seed_sample_data=False,
        )
        assert tgt_res["ok"] is True
        assert tgt_res["tables"] == []
    finally:
        drop_demo_database(pg_cfg, src_name)
        drop_demo_database(pg_cfg, tgt_name)
