"""API integration tests for the FastAPI web backend (web/main.py)."""

from __future__ import annotations

import csv
import io
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from adapters import get_adapter  # noqa: E402
from adapters.base import ConnectionConfig  # noqa: E402
from seed_data import seed_database  # noqa: E402
from web.main import app  # noqa: E402
from web.tenant_state import TENANT_MANAGER  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEMO_WORKSPACES_ROOT", str((tmp_path / "demo_workspaces").resolve()))
    TENANT_MANAGER.reset_all_for_tests()
    yield
    TENANT_MANAGER.reset_all_for_tests()


def test_static_assets_and_defaults() -> None:
    client = TestClient(app)

    resp = client.get("/")
    assert resp.status_code == 200
    assert "Choose your setup" in resp.text
    assert "Try demo" in resp.text
    assert "Try the demo: no database needed" not in resp.text
    assert "Start demo" not in resp.text
    assert "I have my own database" in resp.text
    assert "Migrate between your own databases and check the results. Includes run history." in resp.text
    assert "I have a database server but no data" in resp.text
    assert "Create sample test databases on your server and try a migration safely." in resp.text
    assert "Just want to look around? Click Try demo in the top right. No database needed." in resp.text
    assert "Change mode" in resp.text
    assert "Select database type" in resp.text
    assert "Check it manually" in resp.text
    assert "Download SQL script" in resp.text
    assert "Download sample data script" in resp.text
    assert "sample_source.db" not in resp.text
    assert "sample_target.db" not in resp.text
    assert "Migrate and Validate" in resp.text
    assert "Validate only (no changes)" in resp.text
    assert "Use this to check data that was already migrated, by this app or by another tool." in resp.text
    assert "Extra tables in target" in resp.text
    assert "Leave empty to create a database with the same name as the source." in resp.text
    assert "No runs yet. Your Mode 1 runs will appear here." in resp.text
    assert "History is stored only on this computer." in resp.text
    assert "1. Sample data created" in resp.text
    assert "2. Data copied to the target" in resp.text
    assert "3. Data checked" in resp.text
    assert "Correct = every row and column matched" in resp.text
    assert "Large (50,000+ rows)" in resp.text
    assert "Break the data" in resp.text

    for asset in ("/static/app.js", "/static/style.css"):
        asset_resp = client.get(asset)
        assert asset_resp.status_code == 200

    defaults = client.get("/api/defaults")
    assert defaults.status_code == 200
    data = defaults.json()
    assert "sqlite" in data["supported_databases"]
    assert data["default_ports"]["postgres"] == 5432
    # Mode 1 must have NO pre-filled demo defaults
    assert data["source"]["db_type"] == ""
    assert data["source"]["host"] == ""
    assert data["source"]["database"] == ""
    assert data["source"]["port"] is None
    assert data["target"]["db_type"] == ""
    assert data["target"]["database"] == ""
    assert data["available_tables"] == []


def test_test_connection_endpoint(tmp_path: Path) -> None:
    src_db = tmp_path / "src.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_db)), include_problematic=False)

    client = TestClient(app)
    resp = client.post(
        "/api/test-connection",
        json={"role": "source", "db_type": "sqlite", "database": str(src_db)},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "departments" in body["tables"]

    bad = client.post(
        "/api/test-connection",
        json={"role": "target", "db_type": "unknown_db"},
    )
    assert bad.status_code == 200
    assert bad.json()["ok"] is False


def test_migrate_validate_retry_results_and_csv(tmp_path: Path) -> None:
    src_db = tmp_path / "src.db"
    tgt_db = tmp_path / "tgt.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_db)), include_problematic=True)

    source_cfg = {"db_type": "sqlite", "database": str(src_db)}
    target_cfg = {"db_type": "sqlite", "database": str(tgt_db)}
    client = TestClient(app)

    # 1. Start migration
    mig_resp = client.post(
        "/api/migrate",
        json={"source": source_cfg, "target": target_cfg, "batch_size": 100},
    )
    assert mig_resp.status_code == 200
    job_id = mig_resp.json()["job_id"]

    # 2. Poll progress until done
    progress = {}
    for _ in range(40):
        p_resp = client.get(f"/api/migrate/{job_id}")
        assert p_resp.status_code == 200
        progress = p_resp.json()
        if progress["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert progress["status"] == "completed"
    assert progress["tables_done"] == 9
    assert progress["total_tables"] == 9

    # 3. Check results JSON
    res_resp = client.get("/api/results")
    assert res_resp.status_code == 200
    res_data = res_resp.json()
    assert res_data["has_results"] is True
    assert res_data["summary"]["total_tables"] == 9
    assert res_data["summary"]["transferred_correctly"] == 8

    # 4. Run validation explicitly
    val_resp = client.post(
        "/api/validate",
        json={"source": source_cfg, "target": target_cfg},
    )
    assert val_resp.status_code == 200
    assert val_resp.json()["summary"]["total_tables"] == 9

    # 5. Simulate a missing/failed target table via Validate only and test tenant-isolated retry-failed
    with get_adapter(ConnectionConfig(db_type="sqlite", database=str(tgt_db))) as tgt_adapter:
        with tgt_adapter._ensure_engine().begin() as conn:  # type: ignore[attr-defined]
            from sqlalchemy import text as sql_text

            conn.execute(sql_text('DROP TABLE IF EXISTS "empty_audit_log"'))
    reval_resp = client.post(
        "/api/validate",
        json={"source": source_cfg, "target": target_cfg},
    )
    assert reval_resp.status_code == 200
    assert reval_resp.json()["summary"]["failed"] == 2

    retry_resp = client.post(
        "/api/retry-failed",
        json={"source": source_cfg, "target": target_cfg},
    )
    assert retry_resp.status_code == 200
    retry_job_id = retry_resp.json()["job_id"]

    retry_progress = {}
    for _ in range(40):
        rp_resp = client.get(f"/api/migrate/{retry_job_id}")
        assert rp_resp.status_code == 200
        retry_progress = rp_resp.json()
        if retry_progress["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert retry_progress["status"] == "completed"
    # Both problematic_records (real failure) and departments (simulated failure) are retried
    assert retry_progress["total_tables"] == 2
    assert retry_progress["tables_done"] == 2

    # Full 9-table validation summary is preserved after retry
    after_retry = client.get("/api/results").json()
    assert after_retry["summary"]["total_tables"] == 9

    # 6. Download CSV & JSON reports
    csv_resp = client.get("/api/report.csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    rows = list(csv.reader(io.StringIO(csv_resp.text)))
    assert rows[0] == [
        "Table",
        "Status",
        "Source Rows",
        "Target Rows",
        "Cols (Src/Tgt)",
        "Sample Mismatches",
        "Duration (s)",
        "Error / Notes",
        "Target Database",
        "Same Server",
        "Created By App",
    ]
    assert len(rows) == 10  # header + 9 tables

    json_resp = client.get("/api/report.json")
    assert json_resp.status_code == 200
    j_body = json_resp.json()
    assert j_body["target_database_name"]
    assert "same_server" in j_body
    assert "created_by_app" in j_body
    assert len(j_body["results"]) == 9

    # 7. Unknown job_id returns 404
    missing = client.get("/api/migrate/nonexistent-id")
    assert missing.status_code == 404


def test_mode3_demo_end_to_end_and_reset(tmp_path: Path) -> None:
    client = TestClient(app)

    start_resp = client.post("/api/demo/start")
    assert start_resp.status_code == 200
    job_id = start_resp.json()["job_id"]

    progress: dict = {}
    for _ in range(80):
        p_resp = client.get(f"/api/migrate/{job_id}")
        assert p_resp.status_code == 200
        progress = p_resp.json()
        if progress["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert progress["status"] == "completed"
    assert progress["demo_step"] == "done"

    results = client.get("/api/results").json()
    mc = results["manual_check"]
    assert mc is not None
    demo_src_path = Path(mc["source"]["resolved_path"])
    demo_tgt_path = Path(mc["target"]["resolved_path"])
    assert demo_src_path.exists()
    assert demo_tgt_path.exists()
    assert demo_src_path.is_relative_to((tmp_path / "demo_workspaces").resolve())
    assert demo_src_path.parent == demo_tgt_path.parent

    assert results["has_results"] is True
    assert results["is_demo"] is True
    assert results["demo_metrics"]["size"] == "small"
    assert results["demo_metrics"]["migration_seconds"] > 0
    assert results["demo_metrics"]["rows_per_second"] > 0

    summary = results["summary"]
    assert 8 <= summary["total_tables"] <= 10
    assert summary["transferred_correctly"] >= 1
    assert summary["partially_transferred"] >= 1
    assert summary["failed"] >= 1

    total_src_rows = sum(r["source_rows"] for r in results["results"])
    assert 1000 <= total_src_rows <= 10000

    failed_rows = [r for r in results["results"] if r["status_category"] == "failed"]
    assert failed_rows
    assert (
        failed_rows[0]["demo_note"]
        == "This table was made to fail on purpose so you can see how errors are reported."
    )

    # Check it manually panel metadata and SQL exports
    assert "demo_source.db" in mc["source"]["resolved_path"]
    assert "demo_target.db" in mc["target"]["resolved_path"]
    assert "SELECT COUNT(*)" in mc["source_sql"]
    assert "SELECT * FROM" in mc["target_sql"]

    verify_sql = client.get("/api/verify.sql")
    assert verify_sql.status_code == 200
    assert "SELECT COUNT(*)" in verify_sql.text

    sample_sql = client.get("/api/sample-data.sql?dialect=sqlite")
    assert sample_sql.status_code == 200
    assert "CREATE TABLE" in sample_sql.text
    assert "INSERT INTO" in sample_sql.text

    # Reset demo deletes the isolated session demo SQLite files and clears results
    assert demo_src_path.exists() and demo_tgt_path.exists()

    reset_resp = client.post("/api/demo/reset")
    assert reset_resp.status_code == 200
    reset_body = reset_resp.json()
    assert reset_body["ok"] is True
    assert reset_body["cleared"] is True
    assert not demo_src_path.exists()
    assert not demo_tgt_path.exists()

    cleared_results = client.get("/api/results").json()
    assert cleared_results["has_results"] is False
    assert cleared_results["is_demo"] is False


def test_mode1_connection_checks_oracle_and_selected_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from web.main import ConnectionPayload

    # 1. Oracle payload maps database -> extra.service_name
    ora_cfg = ConnectionPayload(
        db_type="oracle",
        host="db.example.local",
        port=1521,
        user="scott",
        password="super_secret_password",
        database="ORCLPDB1",
    ).to_connection_config()
    assert ora_cfg.extra.get("service_name") == "ORCLPDB1"

    # 2. Missing SQLite source file fails without creating an empty file
    client = TestClient(app)
    missing_path = tmp_path / "does_not_exist.db"
    res = client.post(
        "/api/test-connection",
        json={"role": "source", "db_type": "sqlite", "database": str(missing_path)},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is False
    assert not missing_path.exists()

    # 3. Defaults never expose passwords
    monkeypatch.setenv("SOURCE_PASSWORD", "top_secret_env_pw")
    defaults = client.get("/api/defaults").json()
    assert defaults["source"]["password"] == ""
    assert defaults["target"]["password"] == ""

    # 4. Selected-tables migration in Mode 1 migrates only selected tables
    src_db = tmp_path / "m1_src.db"
    tgt_db = tmp_path / "m1_tgt.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_db)), include_problematic=False)

    mig_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
            "selected_tables": ["departments", "projects"],
            "batch_size": 100,
        },
    )
    assert mig_resp.status_code == 200
    job_id = mig_resp.json()["job_id"]

    progress: dict = {}
    for _ in range(40):
        p = client.get(f"/api/migrate/{job_id}").json()
        progress = p
        if p["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert progress["status"] == "completed"
    results = client.get("/api/results").json()
    assert results["is_demo"] is False
    assert results["summary"]["total_tables"] == 2
    assert {r["table_name"] for r in results["results"]} == {"departments", "projects"}


def test_mode2_sample_db_creation_replace_guard_and_cleanup_sqlite(tmp_path: Path) -> None:
    from adapters import get_adapter
    from web.sample_data import is_permission_error

    assert is_permission_error(RuntimeError("Access denied for user to create database"))
    assert is_permission_error(RuntimeError("permission denied to create database"))

    client = TestClient(app)

    # Create a pre-existing user SQLite database that must NEVER be touched without confirmation
    existing_db = tmp_path / "user_existing.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(existing_db)), include_problematic=False)

    exists_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "sqlite", "database": str(existing_db)},
            "database_name": str(existing_db),
            "replace_existing": False,
        },
    ).json()
    assert exists_resp["ok"] is False
    assert exists_resp["status"] == "exists"
    assert exists_resp["requires_confirmation"] is True
    assert existing_db.exists()

    # Invalid server database name is rejected cleanly
    bad_name = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "postgres", "host": "localhost", "user": "migrator"},
            "database_name": "bad; DROP TABLE users;--",
            "replace_existing": False,
        },
    ).json()
    assert bad_name["ok"] is False
    assert bad_name["status"] == "invalid_name"

    # Create a new sample SQLite source database
    demo_src_db = tmp_path / "migration_demo_source.db"
    demo_tgt_db = tmp_path / "migration_demo_target.db"
    create_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "sqlite", "database": str(demo_src_db)},
            "database_name": str(demo_src_db),
            "role": "source",
            "seed_data": True,
            "replace_existing": False,
        },
    ).json()
    assert create_resp["ok"] is True
    assert create_resp["status"] == "created"
    assert len(create_resp["tables"]) == 10
    assert "problematic_records" in create_resp["tables"]
    assert create_resp["created_demo_count"] == 1
    assert demo_src_db.exists()

    # Verify total rows between 1k and 10k
    with get_adapter(ConnectionConfig(db_type="sqlite", database=str(demo_src_db))) as adapter:
        total_rows = sum(adapter.count_rows(t) for t in adapter.list_tables())
        assert 1000 <= total_rows <= 10000

    # Create a new empty target SQLite database
    tgt_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "sqlite", "database": str(demo_tgt_db)},
            "database_name": str(demo_tgt_db),
            "role": "target",
            "seed_data": False,
            "replace_existing": False,
        },
    ).json()
    assert tgt_resp["ok"] is True
    assert tgt_resp["role"] == "target"
    assert tgt_resp["tables"] == []
    assert tgt_resp["created_demo_count"] == 2
    assert demo_tgt_db.exists()

    # "Your test databases" endpoint returns both source (10 tables) and empty target (0 tables)
    test_dbs = client.get("/api/mode2/demo-databases").json()
    assert test_dbs["count"] == 2
    by_role = {d["role"]: d for d in test_dbs["databases"]}
    assert by_role["source"]["table_count"] == 10
    assert by_role["target"]["table_count"] == 0

    # Replace requires explicit confirmation
    dup_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "sqlite", "database": str(demo_src_db)},
            "database_name": str(demo_src_db),
            "role": "source",
            "replace_existing": False,
        },
    ).json()
    assert dup_resp["ok"] is False
    assert dup_resp["requires_confirmation"] is True

    # Confirmed replace succeeds
    rep_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "sqlite", "database": str(demo_src_db)},
            "database_name": str(demo_src_db),
            "role": "source",
            "replace_existing": True,
        },
    ).json()
    assert rep_resp["ok"] is True

    # Cleanup removes ONLY app-created demo_src_db & demo_tgt_db, leaving user_existing.db intact
    cleanup_resp = client.post("/api/mode2/cleanup").json()
    assert cleanup_resp["ok"] is True
    assert cleanup_resp["remaining_count"] == 0
    assert not demo_src_db.exists()
    assert not demo_tgt_db.exists()
    assert existing_db.exists()


def test_mode2_sample_db_creation_and_cleanup_docker_server() -> None:
    import os
    from adapters import get_adapter

    pg_server = {
        "db_type": "postgres",
        "host": os.getenv("TEST_PG_HOST", "localhost"),
        "port": int(os.getenv("TEST_PG_PORT", "5432")),
        "user": os.getenv("TEST_PG_USER", "migrator"),
        "password": os.getenv("TEST_PG_PASSWORD", "migrator_pass"),
        "database": os.getenv("TEST_PG_DB", "postgres"),
    }
    try:
        with get_adapter(
            ConnectionConfig(
                db_type="postgres",
                host=pg_server["host"],
                port=pg_server["port"],
                user=pg_server["user"],
                password=pg_server["password"],
                database=pg_server["database"],
            )
        ) as adapter:
            ok, msg = adapter.test_connection()
            if not ok:
                pytest.skip(f"Docker Postgres not reachable: {msg}")
    except Exception as exc:
        pytest.skip(f"Docker Postgres not reachable: {exc}")

    client = TestClient(app)
    test_src_name = "migration_demo_source_pytest"
    test_tgt_name = "migration_demo_target_pytest"

    create_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": pg_server,
            "database_name": test_src_name,
            "role": "source",
            "seed_data": True,
            "replace_existing": True,
        },
    ).json()
    assert create_resp["ok"] is True
    assert len(create_resp["tables"]) == 10

    tgt_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": pg_server,
            "database_name": test_tgt_name,
            "role": "target",
            "seed_data": False,
            "replace_existing": True,
        },
    ).json()
    assert tgt_resp["ok"] is True
    assert tgt_resp["tables"] == []

    dup_resp = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": pg_server,
            "database_name": test_src_name,
            "role": "source",
            "replace_existing": False,
        },
    ).json()
    assert dup_resp["ok"] is False
    assert dup_resp["requires_confirmation"] is True

    cleanup_resp = client.post("/api/mode2/cleanup").json()
    assert cleanup_resp["ok"] is True
    assert test_src_name in cleanup_resp["removed"]
    assert test_tgt_name in cleanup_resp["removed"]


def test_validate_only_is_strictly_read_only_and_handles_missing_and_extra_tables(
    tmp_path: Path,
) -> None:
    import hashlib
    import sqlite3

    src_db = tmp_path / "ro_src.db"
    tgt_db = tmp_path / "ro_tgt.db"

    # Build source with 2 tables: items (present in target) and missing_tbl (absent in target)
    with sqlite3.connect(src_db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES (1, 'alpha'), (2, 'beta')")
        conn.execute("CREATE TABLE missing_tbl (id INTEGER PRIMARY KEY, note TEXT)")
        conn.execute("INSERT INTO missing_tbl VALUES (1, 'only in source')")
        conn.commit()

    # Build target with items (matching) and extra_only_tbl (only in target, no migration_log)
    with sqlite3.connect(tgt_db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES (1, 'alpha'), (2, 'beta')")
        conn.execute("CREATE TABLE extra_only_tbl (id INTEGER PRIMARY KEY, tag TEXT)")
        conn.execute("INSERT INTO extra_only_tbl VALUES (10, 'extra')")
        conn.commit()

    src_sha_before = hashlib.sha256(src_db.read_bytes()).hexdigest()
    tgt_sha_before = hashlib.sha256(tgt_db.read_bytes()).hexdigest()

    client = TestClient(app)

    # Non-existent SQLite target must fail cleanly without creating a file
    missing_file = tmp_path / "never_created.db"
    bad_val = client.post(
        "/api/validate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(missing_file)},
        },
    )
    assert bad_val.status_code == 400
    assert not missing_file.exists()

    # Read-only validation against existing source & target
    val_resp = client.post(
        "/api/validate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
        },
    )
    assert val_resp.status_code == 200
    body = val_resp.json()

    # Confirm zero writes to source, target, or cwd migration_results.json
    assert hashlib.sha256(src_db.read_bytes()).hexdigest() == src_sha_before
    assert hashlib.sha256(tgt_db.read_bytes()).hexdigest() == tgt_sha_before
    assert not (tmp_path / "migration_results.json").exists()

    # Provenance metadata: Validated only + run_id + timestamp
    assert body["run_mode"] == "validated_only"
    assert body["run_label"] == "Validated only"
    assert body["run_id"]
    assert body["generated_at"]

    # Extra target table is listed separately and NOT counted as a failure
    assert body["extra_target_tables"] == ["extra_only_tbl"]
    assert body["summary"]["total_tables"] == 2
    assert body["summary"]["transferred_correctly"] == 1
    assert body["summary"]["failed"] == 1

    by_name = {r["table_name"]: r for r in body["results"]}
    assert by_name["items"]["status_category"] == "correct"
    assert by_name["missing_tbl"]["status_category"] == "failed"
    assert by_name["missing_tbl"]["error_message"] == "Table missing in target"

    # Now verify /api/migrate sets "Migrated and validated" provenance
    mig_tgt_db = tmp_path / "mig_tgt.db"
    mig_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(mig_tgt_db)},
        },
    )
    assert mig_resp.status_code == 200
    job_id = mig_resp.json()["job_id"]
    for _ in range(40):
        p = client.get(f"/api/migrate/{job_id}").json()
        if p["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    res_after = client.get("/api/results").json()
    assert res_after["run_mode"] == "migrated_and_validated"
    assert res_after["run_label"] == "Migrated and validated"
    assert res_after["run_id"] == job_id
    assert res_after["generated_at"]


def test_same_server_detection_and_target_plan() -> None:
    import socket

    from web.sample_data import (
        detect_same_server,
        resolve_target_database_plan,
        sanitize_database_name_for_dialect,
    )

    # 1. localhost vs 127.0.0.1 vs ::1 vs hostname are the SAME server (regardless of credentials)
    local_a = ConnectionConfig(
        db_type="postgres", host="localhost", port=5432, user="alice", password="pw1", database="orders"
    )
    local_b = ConnectionConfig(
        db_type="postgres", host="127.0.0.1", port=5432, user="bob", password="pw2", database=""
    )
    local_v6 = ConnectionConfig(
        db_type="postgresql", host="::1", port=5432, user="charlie", password="pw3", database="Orders"
    )
    local_hostname = ConnectionConfig(
        db_type="postgres", host=socket.gethostname(), port=5432, user="dave", password="pw4", database=""
    )
    assert detect_same_server(local_a, local_b)["same_server"] is True
    assert detect_same_server(local_a, local_v6)["same_server"] is True
    assert detect_same_server(local_a, local_hostname)["same_server"] is True

    # 2. Different ports on localhost are DIFFERENT servers (e.g. two Docker containers)
    other_port = ConnectionConfig(
        db_type="postgres", host="localhost", port=5433, user="alice", password="pw1", database=""
    )
    assert detect_same_server(local_a, other_port)["same_server"] is False

    # 3. Remote different server + empty target name -> uses source DB name (not _migrated)
    remote_tgt = ConnectionConfig(
        db_type="postgres", host="db2.example.invalid", port=5432, user="tgt_u", password="pw", database=""
    )
    client = TestClient(app)
    plan_diff = client.post(
        "/api/target-plan",
        json={
            "source": {"db_type": "postgres", "host": "localhost", "port": 5432, "user": "alice", "database": "AppOrders"},
            "target": {"db_type": "postgres", "host": "db2.example.invalid", "port": 5432, "user": "bob", "database": ""},
        },
    ).json()
    assert plan_diff["same_server"] is False
    assert plan_diff["blocked"] is False
    assert plan_diff["target_database_name"] == "apporders"  # lowercase for Postgres
    assert plan_diff["sanitized_changed"] is True

    # 4. Same server (different credentials) + same DB name (case-insensitive) -> blocked!
    plan_same_db = resolve_target_database_plan(local_a, local_v6)
    assert plan_same_db["same_server"] is True
    assert plan_same_db["blocked"] is True
    assert "Source and target would be the same database" in plan_same_db["block_reason"]

    # 5. Same server + empty target name -> auto-suggest <source>_migrated
    plan_auto = resolve_target_database_plan(local_a, local_b)
    assert plan_auto["same_server"] is True
    assert plan_auto["blocked"] is False
    assert plan_auto["auto_renamed"] is True
    assert plan_auto["target_database_name"] == "orders_migrated"

    # 6. Sanitization: reserved names & length limits
    res_pg, changed_pg, _ = sanitize_database_name_for_dialect("postgres", "postgres")
    assert res_pg == "postgres_db"
    assert changed_pg is True

    long_name = "A" * 80
    res_len, _, _ = sanitize_database_name_for_dialect("postgres", long_name)
    assert len(res_len) == 63
    assert res_len == res_len.lower()

    # 7. Oracle cannot auto-create without a service name
    plan_ora = resolve_target_database_plan(
        local_a,
        ConnectionConfig(db_type="oracle", host="oracle.example.invalid", port=1521, user="u", database=""),
    )
    assert plan_ora["blocked"] is True
    assert "Cannot create Oracle database automatically" in plan_ora["block_reason"]


def test_sqlite_optional_target_same_file_block_and_skip_replace(tmp_path: Path) -> None:
    src_db = tmp_path / "OrdersSource.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_db)), include_problematic=False)
    client = TestClient(app)

    # 1. Target SQLite test-connection with EMPTY database path
    tc_resp = client.post(
        "/api/test-connection",
        json={
            "role": "target",
            "db_type": "sqlite",
            "database": "",
            "target_folder": "data",
            "peer": {"role": "source", "db_type": "sqlite", "database": str(src_db)},
        },
    )
    assert tc_resp.status_code == 200
    tc_body = tc_resp.json()
    assert tc_body["ok"] is True
    assert tc_body["database_created"] is False
    assert tc_body["same_server"] is False
    assert tc_body["target_database_name"].endswith("OrdersSource.db")

    # 2. Same SQLite file as source MUST be blocked
    blocked_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(src_db)},
        },
    )
    assert blocked_resp.status_code == 400
    assert "same database" in blocked_resp.json()["detail"].lower()

    # 3. confirm_create=False gates creation before proceeding
    gate_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": ""},
            "target_folder": "data",
            "confirm_create": False,
        },
    )
    assert gate_resp.status_code == 409

    # 4. Empty SQLite target with confirm_create=True creates data/OrdersSource.db
    mig_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": ""},
            "target_folder": "data",
            "confirm_create": True,
        },
    )
    assert mig_resp.status_code == 200
    m_body = mig_resp.json()
    assert m_body["database_created"] is True
    assert m_body["created_by_app"] is True
    assert m_body["same_server"] is False
    expected_tgt = (tmp_path / "data" / "OrdersSource.db").resolve()
    assert Path(m_body["target_database_name"]).resolve() == expected_tgt
    job_id = m_body["job_id"]
    for _ in range(40):
        p = client.get(f"/api/migrate/{job_id}").json()
        if p["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert expected_tgt.exists()

    results = client.get("/api/results").json()
    assert results["created_by_app"] is True
    assert results["database_created"] is True
    assert results["same_server"] is False
    assert Path(results["target_database_name"]).resolve() == expected_tgt

    # 5. If source itself is inside data/OrdersSource.db and target path is empty -> auto-suggest _migrated
    plan_same_sqlite_dir = client.post(
        "/api/target-plan",
        json={
            "source": {"db_type": "sqlite", "database": str(expected_tgt)},
            "target": {"db_type": "sqlite", "database": ""},
            "target_folder": "data",
        },
    ).json()
    assert plan_same_sqlite_dir["blocked"] is False
    assert plan_same_sqlite_dir["auto_renamed"] is True
    assert plan_same_sqlite_dir["target_database_name"].endswith("OrdersSource_migrated.db")

    # 6. Existing table policy: "skip" leaves pre-existing target table intact; "replace" overwrites it
    import sqlite3

    partial_tgt = tmp_path / "partial_existing.db"
    with sqlite3.connect(partial_tgt) as conn:
        conn.execute("CREATE TABLE departments (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE extra_custom (x INTEGER)")
        conn.commit()

    skip_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(partial_tgt)},
            "selected_tables": ["departments"],
            "existing_table_policy": "skip",
        },
    )
    assert skip_resp.status_code == 200
    skip_job = skip_resp.json()["job_id"]
    for _ in range(40):
        p = client.get(f"/api/migrate/{skip_job}").json()
        if p["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    with sqlite3.connect(partial_tgt) as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
        extra_cnt = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='extra_custom'"
        ).fetchone()[0]
    assert cnt == 0  # Skipped!
    assert extra_cnt == 1

    replace_resp = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(partial_tgt)},
            "selected_tables": ["departments"],
            "existing_table_policy": "replace",
        },
    )
    assert replace_resp.status_code == 200
    rep_job = replace_resp.json()["job_id"]
    for _ in range(40):
        p = client.get(f"/api/migrate/{rep_job}").json()
        if p["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    with sqlite3.connect(partial_tgt) as conn:
        cnt_after = conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
    assert cnt_after > 0


def test_optional_target_db_creation_on_docker_postgres_if_running() -> None:
    import os
    from sqlalchemy import create_engine, text

    pg_host = os.getenv("TEST_POSTGRES_HOST", "localhost")
    pg_port = int(os.getenv("TEST_POSTGRES_PORT", "5432"))
    pg_user = os.getenv("TEST_POSTGRES_USER", "migrator")
    pg_pass = os.getenv("TEST_POSTGRES_PASSWORD", "migrator123")
    src_db_name = "test_src_pg_opt"

    try:
        eng = create_engine(
            f"postgresql+psycopg2://{pg_user}:{pg_pass}@{pg_host}:{pg_port}/postgres",
            isolation_level="AUTOCOMMIT",
        )
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
            conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db_name}"'))
            conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db_name}_migrated"'))
            conn.execute(text(f'CREATE DATABASE "{src_db_name}"'))
    except Exception:
        pytest.skip("PostgreSQL container not reachable on localhost:5432")

    try:
        seed_database(
            ConnectionConfig(
                db_type="postgres", host=pg_host, port=pg_port, user=pg_user, password=pg_pass, database=src_db_name
            ),
            include_problematic=False,
        )
        client = TestClient(app)
        resp = client.post(
            "/api/migrate",
            json={
                "source": {
                    "db_type": "postgres",
                    "host": pg_host,
                    "port": pg_port,
                    "user": pg_user,
                    "password": pg_pass,
                    "database": src_db_name,
                },
                "target": {
                    "db_type": "postgres",
                    "host": "127.0.0.1",
                    "port": pg_port,
                    "user": pg_user,
                    "password": pg_pass,
                    "database": "",
                },
                "selected_tables": ["departments"],
                "confirm_create": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["same_server"] is True
        assert body["database_created"] is True
        assert body["target_database_name"] == f"{src_db_name}_migrated"
        job_id = body["job_id"]
        for _ in range(60):
            p = client.get(f"/api/migrate/{job_id}").json()
            if p["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert p["status"] == "completed"
    finally:
        with eng.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db_name}_migrated"'))
            conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db_name}"'))
        eng.dispose()


def test_mode1_history_scope_security_filters_compare_and_delete(tmp_path: Path) -> None:
    import sqlite3

    src_db = tmp_path / "hist_source.db"
    tgt_db = tmp_path / "hist_target.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_db)), include_problematic=False)

    client = TestClient(app)

    # 1. Empty state in Mode 1
    client.post("/api/mode", json={"mode": "mode1"})
    empty_hist = client.get("/api/history")
    assert empty_hist.status_code == 200
    assert empty_hist.json()["runs"] == []

    # 2. Mode 3 (demo) runs MUST NOT save history, and /api/history returns error in Mode 3
    demo_start = client.post("/api/demo/start")
    assert demo_start.status_code == 200
    demo_job = demo_start.json()["job_id"]
    for _ in range(80):
        dp = client.get(f"/api/migrate/{demo_job}").json()
        if dp["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert client.get("/api/history").status_code == 403
    assert client.delete("/api/history").status_code == 403

    # Switch back to Mode 1 -> still zero runs saved from Demo
    client.post("/api/mode", json={"mode": "mode1"})
    assert client.get("/api/history").json()["runs"] == []

    # 3. Mode 2 runs MUST NOT save history, and /api/history returns error in Mode 2
    client.post("/api/mode", json={"mode": "mode2"})
    assert client.get("/api/history").status_code == 403
    mode2_tgt = tmp_path / "mode2_tgt.db"
    m2_mig = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(mode2_tgt)},
            "selected_tables": ["departments"],
            "app_mode": "mode2",
        },
    )
    assert m2_mig.status_code == 200
    m2_job = m2_mig.json()["job_id"]
    for _ in range(40):
        if client.get(f"/api/migrate/{m2_job}").json()["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    client.post("/api/mode", json={"mode": "mode1"})
    assert client.get("/api/history").json()["runs"] == []

    # 4. Run Mode 1 Validate Only on missing table -> Run 1 has a failure
    with sqlite3.connect(tgt_db) as conn:
        conn.execute("CREATE TABLE departments (id INTEGER PRIMARY KEY, name TEXT)")
        conn.commit()

    val1 = client.post(
        "/api/validate",
        json={
            "source": {
                "db_type": "sqlite",
                "database": str(src_db),
                "user": "SECRET_SRC_USER_XYZ",
                "password": "SECRET_SRC_PASS_XYZ",
            },
            "target": {
                "db_type": "sqlite",
                "database": str(tgt_db),
                "user": "SECRET_TGT_USER_XYZ",
                "password": "SECRET_TGT_PASS_XYZ",
            },
            "selected_tables": ["departments", "employees"],
            "app_mode": "mode1",
        },
    )
    assert val1.status_code == 200
    run1_id = val1.json()["run_id"]

    # 5. Run Mode 1 Migrate and Validate -> Run 2 fixes both tables (all correct)
    mig2 = client.post(
        "/api/migrate",
        json={
            "source": {
                "db_type": "sqlite",
                "database": str(src_db),
                "user": "SECRET_SRC_USER_XYZ",
                "password": "SECRET_SRC_PASS_XYZ",
            },
            "target": {
                "db_type": "sqlite",
                "database": str(tgt_db),
                "user": "SECRET_TGT_USER_XYZ",
                "password": "SECRET_TGT_PASS_XYZ",
            },
            "selected_tables": ["departments", "employees"],
            "app_mode": "mode1",
        },
    )
    assert mig2.status_code == 200
    run2_id = mig2.json()["job_id"]
    for _ in range(40):
        if client.get(f"/api/migrate/{run2_id}").json()["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    # 6. Verify both runs exist in history.db and NO username/password appears anywhere in history.db
    hist_db = tmp_path / "data" / "history.db"
    assert hist_db.exists()
    raw_bytes = hist_db.read_bytes()
    for secret in (
        b"SECRET_SRC_USER_XYZ",
        b"SECRET_SRC_PASS_XYZ",
        b"SECRET_TGT_USER_XYZ",
        b"SECRET_TGT_PASS_XYZ",
    ):
        assert secret not in raw_bytes

    all_runs = client.get("/api/history").json()["runs"]
    assert len(all_runs) == 2
    assert all_runs[0]["run_id"] == run2_id  # newest first
    assert all_runs[0]["run_type"] == "Migrated and validated"
    assert all_runs[1]["run_id"] == run1_id
    assert all_runs[1]["run_type"] == "Validated only"

    # 7. Filters work cleanly
    assert len(client.get("/api/history?run_type=Validated%20only").json()["runs"]) == 1
    assert len(client.get("/api/history?status=all_correct").json()["runs"]) == 1
    assert len(client.get("/api/history?status=has_failures").json()["runs"]) == 1
    assert len(client.get("/api/history?db=hist_target").json()["runs"]) == 2
    assert len(client.get("/api/history?db=does_not_exist").json()["runs"]) == 0

    # 8. Open saved run & export CSV / JSON
    saved1 = client.get(f"/api/history/{run1_id}").json()
    assert saved1["is_history_view"] is True
    assert saved1["summary"]["total_tables"] == 2
    assert saved1["summary"]["failed"] >= 1

    csv_resp = client.get(f"/api/history/{run2_id}/report.csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]

    json_resp = client.get(f"/api/history/{run2_id}/report.json")
    assert json_resp.status_code == 200
    assert json_resp.json()["run_id"] == run2_id

    # 9. Compare two runs shows exact status improvements
    cmp_resp = client.get(f"/api/history/compare?a={run1_id}&b={run2_id}")
    assert cmp_resp.status_code == 200
    cmp_body = cmp_resp.json()
    assert cmp_body["earlier_run"]["run_id"] == run1_id
    assert cmp_body["later_run"]["run_id"] == run2_id
    assert cmp_body["summary"]["improved"] == 2
    assert cmp_body["summary"]["regressed"] == 0
    assert len(cmp_body["trend"]) == 2
    diffs_by_tbl = {d["table_name"]: d for d in cmp_body["table_diffs"]}
    assert diffs_by_tbl["employees"]["earlier_category"] == "failed"
    assert diffs_by_tbl["employees"]["later_category"] == "correct"
    assert diffs_by_tbl["employees"]["change"] == "improved"

    # 10. Delete one run & Clear all work
    del_one = client.delete(f"/api/history/{run1_id}")
    assert del_one.status_code == 200
    assert len(client.get("/api/history").json()["runs"]) == 1

    del_all = client.delete("/api/history")
    assert del_all.status_code == 200
    assert del_all.json()["deleted_count"] == 1
    assert client.get("/api/history").json()["runs"] == []


def test_demo_size_presets_break_data_validate_only_and_no_history(tmp_path: Path) -> None:
    import hashlib

    from web.sample_data import get_demo_size_info

    client = TestClient(app)

    # 1. Verify demo size presets include Large with 50,000+ rows
    defaults = client.get("/api/defaults").json()
    sizes = {d["size"]: d for d in defaults["demo_sizes"]}
    assert sizes["small"]["planned_rows"] < 10000
    assert sizes["medium"]["planned_rows"] >= 10000
    assert sizes["large"]["planned_rows"] >= 50000
    assert get_demo_size_info("large")["planned_rows"] >= 50000

    # Create an unrelated SQLite file outside demo_data/ to confirm break touches ONLY demo_target.db
    outside_db = tmp_path / "outside.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(outside_db)), include_problematic=False)
    outside_sha_before = hashlib.sha256(outside_db.read_bytes()).hexdigest()

    # 2. Run Small demo
    start_resp = client.post("/api/demo/start", json={"size": "small"})
    assert start_resp.status_code == 200
    assert start_resp.json()["demo_size"] == "small"
    job_id = start_resp.json()["job_id"]
    for _ in range(80):
        p = client.get(f"/api/migrate/{job_id}").json()
        if p["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)
    assert p["status"] == "completed"

    before_res = client.get("/api/results").json()
    before_correct = before_res["summary"]["transferred_correctly"]
    demo_src = Path(before_res["manual_check"]["source"]["resolved_path"])
    demo_tgt = Path(before_res["manual_check"]["target"]["resolved_path"])
    src_sha_before = hashlib.sha256(demo_src.read_bytes()).hexdigest()
    tgt_sha_before = hashlib.sha256(demo_tgt.read_bytes()).hexdigest()

    # 3. "Break the data" modifies ONLY demo_data/demo_target.db
    brk = client.post("/api/demo/break")
    assert brk.status_code == 200
    brk_body = brk.json()
    assert brk_body["ok"] is True
    assert len(brk_body["changes"]) >= 3
    assert hashlib.sha256(demo_src.read_bytes()).hexdigest() == src_sha_before
    assert hashlib.sha256(outside_db.read_bytes()).hexdigest() == outside_sha_before
    assert hashlib.sha256(demo_tgt.read_bytes()).hexdigest() != tgt_sha_before

    # 4. "Validate only" catches the broken tables and builds Before/After comparison
    val_resp = client.post("/api/demo/validate")
    assert val_resp.status_code == 200
    val_body = val_resp.json()
    assert val_body["is_demo"] is True
    assert val_body["run_mode"] == "validated_only"
    assert val_body["manual_check"] is not None

    cmp_data = val_body["demo_comparison"]
    assert cmp_data is not None
    assert cmp_data["before"]["transferred_correctly"] == before_correct
    assert cmp_data["after"]["transferred_correctly"] < before_correct
    assert cmp_data["after"]["partially_transferred"] > cmp_data["before"]["partially_transferred"]

    by_tbl = {r["table_name"]: r for r in val_body["results"]}
    for broken_tbl in ("activity_logs", "assignments", "special_chars_notes", "employees"):
        assert by_tbl[broken_tbl]["status_category"] == "partial"
        assert by_tbl[broken_tbl]["diff_summary"]

    # 5. Reset removes demo files cleanly, and NO demo step saved anything to Mode 1 history
    rst = client.post("/api/demo/reset")
    assert rst.status_code == 200
    assert not demo_src.exists()
    assert not demo_tgt.exists()

    client.post("/api/mode", json={"mode": "mode1"})
    assert client.get("/api/history").json()["runs"] == []


def test_header_two_card_landing_and_history_visibility() -> None:
    import re

    client = TestClient(app)
    html = client.get("/").text
    js = client.get("/static/app.js").text

    # 1. Persistent header appears outside landing-view & workspace-view (so it's on every page)
    nav_pos = html.index('class="top-nav"')
    landing_pos = html.index('id="landing-view"')
    workspace_pos = html.index('id="workspace-view"')
    assert nav_pos < landing_pos < workspace_pos
    assert 'id="btn-try-demo"' in html[nav_pos:landing_pos]
    assert "Try demo" in html[nav_pos:landing_pos]

    # 2. Landing page has exactly TWO mode cards and no demo hero card
    landing_section = html[landing_pos:workspace_pos]
    cards = re.findall(r'<section\s+class="mode-card"', landing_section)
    assert len(cards) == 2
    assert 'id="card-mode-1"' in landing_section
    assert 'id="card-mode-2"' in landing_section
    assert "hero-card" not in html
    assert "Just want to look around? Click Try demo in the top right. No database needed." in landing_section

    # 3. Exit demo & Demo mode badge wiring in app.js
    assert '"Exit demo"' in js
    assert "Demo mode" in html[nav_pos:landing_pos]

    # 4. History tab UI is gated to Mode 1 in JS, and API rejects Mode 2 and Demo
    assert 'const isMode1 = state.mode === "mode1";' in js
    assert 'els.mode1TabsBar.classList.toggle("hidden", !isMode1)' in js

    assert client.post("/api/mode", json={"mode": "mode2"}).status_code == 200
    assert client.get("/api/history").status_code == 403

    assert client.post("/api/mode", json={"mode": "demo"}).status_code == 200
    assert client.get("/api/history").status_code == 403

    assert client.post("/api/mode", json={"mode": "mode1"}).status_code == 200
    assert client.get("/api/history").status_code == 200


def test_theme_toggle_header_storage_and_system_preference() -> None:
    """Header theme toggle exists across pages, restores saved choice, and falls back to system preference."""
    import json
    import re
    import shutil
    import subprocess

    client = TestClient(app)

    html = client.get("/").text
    css = client.get("/static/style.css").text
    js = client.get("/static/app.js").text

    # 1. Theme toggle lives in top-nav header next to Try demo, visible on landing and workspace (demo/mode1/mode2)
    nav_pos = html.index('<nav class="top-nav"')
    landing_pos = html.index('id="landing-view"')
    workspace_pos = html.index('id="workspace-view"')
    assert nav_pos < landing_pos < workspace_pos

    nav_html = html[nav_pos:landing_pos]
    assert 'id="btn-theme-toggle"' in nav_html
    assert 'id="btn-try-demo"' in nav_html
    assert nav_html.index('id="btn-theme-toggle"') < nav_html.index('id="btn-try-demo"')
    assert 'class="icon-sun"' in nav_html
    assert 'class="icon-moon"' in nav_html
    assert 'aria-label="Switch to dark mode"' in nav_html
    assert 'aria-pressed="false"' in nav_html

    # 2. Inline head script runs before stylesheet link to prevent flash of wrong theme
    head_end = html.index("</head>")
    head_html = html[:head_end]
    css_link_pos = head_html.index("/static/style.css")
    script_match = re.search(r"<script>(.*?)</script>", head_html, re.DOTALL)
    assert script_match is not None
    assert script_match.end() < css_link_pos
    inline_script = script_match.group(1)

    # 3. CSS & JS theme support markers
    assert "color-scheme: light dark;" in css
    assert ':root[data-theme="dark"]' in css
    assert "prefers-reduced-motion" in css
    assert "function updateChartsTheme()" in js
    assert 'localStorage.setItem("theme", next)' in js
    assert "prefers-color-scheme: dark" in js

    # 4. Execute inline pre-render script in Node (if available) for saved choice & system fallback
    node_exe = shutil.which("node")
    if node_exe:
        runner = r"""
const code = process.argv[1];
const cases = [
  { stored: "dark", sysDark: false, throws: false, expected: "dark" },
  { stored: "light", sysDark: true, throws: false, expected: "light" },
  { stored: null, sysDark: true, throws: false, expected: "dark" },
  { stored: null, sysDark: false, throws: false, expected: "light" },
  { stored: null, sysDark: true, throws: true, expected: "dark" },
];
const out = [];
for (const c of cases) {
  const attrs = {};
  const document = { documentElement: { setAttribute: (k, v) => { attrs[k] = v; } } };
  const localStorage = {
    getItem: () => {
      if (c.throws) throw new Error("storage blocked");
      return c.stored;
    },
  };
  const window = {
    matchMedia: () => ({ matches: c.sysDark }),
  };
  const fn = new Function("document", "localStorage", "window", code);
  fn(document, localStorage, window);
  out.push({ actual: attrs["data-theme"], expected: c.expected });
}
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(
            [node_exe, "-e", runner, inline_script],
            capture_output=True,
            text=True,
            check=True,
        )
        results = json.loads(proc.stdout.strip())
        assert all(r["actual"] == r["expected"] for r in results), results





