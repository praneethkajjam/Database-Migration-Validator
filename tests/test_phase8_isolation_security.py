"""Phase 8 multi-tenant isolation, SSRF protection, restart recovery, and concurrency tests."""

from __future__ import annotations

import concurrent.futures
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from adapters import get_adapter  # noqa: E402
from adapters.base import ConnectionConfig  # noqa: E402
from adapters.ssrf import (  # noqa: E402
    SSRFBlockedError,
    validate_database_target,
)
from auth.rbac import ROLE_ADMIN, ROLE_OWNER, ROLE_USER  # noqa: E402
from auth.security import hash_password, hash_token  # noqa: E402
from platform_db.config import normalize_database_url, reload_settings  # noqa: E402
from platform_db.database import dispose_all_engines, rollback_migrations, run_migrations  # noqa: E402
from platform_db.models import ActivityLog, MigrationHistory, User, UserSession  # noqa: E402
from platform_db.recovery import (  # noqa: E402
    INTERRUPTED_EXPLANATION,
    recover_interrupted_jobs,
)
from seed_data import seed_database  # noqa: E402
from web.demo_workspace import (  # noqa: E402
    DemoWorkspaceAccessError,
    DemoWorkspaceManager,
)
from web.history_store import (  # noqa: E402
    PostgresHistoryAdapter,
    SQLiteHistoryAdapter,
    migrate_sqlite_history_to_postgres,
)
from web.main import app  # noqa: E402
from web.tenant_state import TENANT_MANAGER  # noqa: E402

DEFAULT_DOCKER_PLATFORM_DB_URL = (
    "postgresql+psycopg2://platform_migrator:platform_pass@localhost:5433/platform_db"
)


def _require_platform_db_or_skip() -> str:
    url = normalize_database_url(os.getenv("PLATFORM_TEST_DATABASE_URL") or DEFAULT_DOCKER_PLATFORM_DB_URL)
    assert url is not None
    engine = create_engine(url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"Local Docker platform_db not reachable on port 5433: {exc}")
    finally:
        engine.dispose()
    return url


def _make_user(email: str, display_name: str, role: str = ROLE_USER) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid.uuid4(),
        email=email,
        display_name=display_name,
        password_hash=hash_password("Strong-Test-Password-99!"),
        role=role,
        email_verified_at=now,
        is_active=True,
        created_at=now,
        updated_at=now,
    )


def _make_session(user: User, token: str | None = None) -> UserSession:
    now = datetime.now(timezone.utc)
    return UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=hash_token(token or f"sess_{user.id}_{uuid.uuid4().hex}"),
        created_at=now,
        expires_at=now + timedelta(hours=24),
        last_seen_at=now,
        revoked_at=None,
    )


@pytest.fixture(autouse=True)
def _clean_phase8_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEMO_WORKSPACES_ROOT", str((tmp_path / "demo_workspaces").resolve()))
    TENANT_MANAGER.reset_all_for_tests()
    app.dependency_overrides.clear()
    dispose_all_engines()
    for var in (
        "DATABASE_URL",
        "APP_ENV",
        "AUTH_REQUIRED",
        "OWNER_EMAIL",
        "ALLOW_PRIVATE_DB_TARGETS",
    ):
        monkeypatch.delenv(var, raising=False)
    reload_settings()
    yield
    app.dependency_overrides.clear()
    TENANT_MANAGER.reset_all_for_tests()
    dispose_all_engines()


# ---------------------------------------------------------------------------
# A. SSRF Protection & DNS Rebinding & Connection Hardening
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_host,port",
    [
        ("localhost", 5432),
        ("LOCALHOST.localdomain", 5432),
        ("internal-db.local", 3306),
        ("db.internal", 5432),
        ("metadata.google.internal", 5432),
        ("127.0.0.1", 5432),
        ("127.0.0.5", 3306),
        ("0.0.0.0", 5432),
        ("2130706433", 5432),  # decimal 127.0.0.1
        ("0x7f000001", 5432),  # hex 127.0.0.1
        ("0177.0.0.1", 5432),  # octal 127.0.0.1
        ("127.1", 5432),       # shortened IPv4
        ("::1", 5432),
        ("::ffff:127.0.0.1", 5432),
        ("10.0.0.8", 5432),
        ("172.16.10.20", 3306),
        ("192.168.1.50", 1433),
        ("100.64.0.1", 5432),
        ("100.100.100.200", 5432),
        ("169.254.169.254", 5432),
        ("169.254.170.2", 5432),
        ("fe80::1", 5432),
        ("fc00::1", 5432),
        ("fd00:ec2::254", 5432),
    ],
)
def test_ssrf_blocks_loopback_private_linklocal_metadata_and_obfuscations(bad_host: str, port: int) -> None:
    cfg = ConnectionConfig(db_type="postgres", host=bad_host, port=port, user="u", password="p", database="d")
    with pytest.raises(SSRFBlockedError):
        validate_database_target(cfg, platform_db_url=None, allow_private_targets=False)


def test_ssrf_blocks_dns_to_private_dns_rebinding_ports_and_platform_db(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. DNS name resolving to mixed public + private IP is blocked
    cfg_mixed = ConnectionConfig(db_type="postgres", host="db.public.example", port=5432, database="app")
    with pytest.raises(SSRFBlockedError):
        validate_database_target(
            cfg_mixed,
            allow_private_targets=False,
            resolver=lambda _h, _p: ["93.184.216.34", "127.0.0.1"],
        )

    # 2. DNS rebinding simulation: 1st lookup returns public IP, 2nd lookup flips to internal or different IP
    calls = {"n": 0}

    def _rebinding_resolver(_host: str, _port: int) -> list[str]:
        calls["n"] += 1
        return ["93.184.216.34"] if calls["n"] == 1 else ["169.254.169.254"]

    with pytest.raises(SSRFBlockedError):
        validate_database_target(cfg_mixed, allow_private_targets=False, resolver=_rebinding_resolver)

    calls_flip = {"n": 0}

    def _flip_public_resolver(_host: str, _port: int) -> list[str]:
        calls_flip["n"] += 1
        return ["93.184.216.34"] if calls_flip["n"] == 1 else ["1.1.1.1"]

    with pytest.raises(SSRFBlockedError, match="DNS"):
        validate_database_target(cfg_mixed, allow_private_targets=False, resolver=_flip_public_resolver)

    # 3. Platform database target is blocked EVEN if public IP or local opt-in is enabled
    platform_url = "postgresql+psycopg2://platform_user:SuperSecretPlatformPw@93.184.216.34:5432/platform_db"
    cfg_own_pg = ConnectionConfig(db_type="postgres", host="93.184.216.34", port=5432, database="postgres")
    with pytest.raises(SSRFBlockedError) as exc_info:
        validate_database_target(cfg_own_pg, platform_db_url=platform_url, allow_private_targets=True)
    assert "SuperSecretPlatformPw" not in str(exc_info.value)

    # 4. Prohibited infrastructure ports rejected
    for bad_port in (22, 80, 443, 6379, 8080):
        with pytest.raises(SSRFBlockedError):
            validate_database_target(
                ConnectionConfig(db_type="postgres", host="93.184.216.34", port=bad_port, database="app"),
                allow_private_targets=False,
            )

    # 5. ALLOW_PRIVATE_DB_TARGETS is ignored outside APP_ENV=local
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ALLOW_PRIVATE_DB_TARGETS", "true")
    monkeypatch.setenv("DATABASE_URL", platform_url)
    monkeypatch.setenv("SECRET_KEY", "prod-key")
    reload_settings()
    with pytest.raises(SSRFBlockedError):
        validate_database_target(ConnectionConfig(db_type="postgres", host="127.0.0.1", port=5432, database="app"))

    # 6. Legitimate public external database target is allowed and pins IP (with NullPool)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.delenv("ALLOW_PRIVATE_DB_TARGETS", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    reload_settings()

    resolved = validate_database_target(
        ConnectionConfig(db_type="postgres", host="db.external.example", port=5432, database="prod"),
        platform_db_url=platform_url,
        resolver=lambda _h, _p: ["1.1.1.1"],
    )
    assert resolved is not None
    assert resolved.pinned_ip == "1.1.1.1"

    captured_engines: list[dict[str, Any]] = []
    import adapters.base as base_mod

    monkeypatch.setattr("adapters.ssrf._default_dns_resolve", lambda _h, _p: ["1.1.1.1"])
    monkeypatch.setattr(
        base_mod,
        "create_engine",
        lambda url, **kw: captured_engines.append({"url": url, "kw": kw}) or object(),
    )
    pg_adapter = get_adapter(ConnectionConfig(db_type="postgres", host="db.external.example", port=5432, database="prod"))
    pg_adapter.connect()
    assert captured_engines[-1]["kw"]["poolclass"] is NullPool
    assert captured_engines[-1]["kw"]["connect_args"]["hostaddr"] == "1.1.1.1"
    pg_adapter.engine = None

    my_adapter = get_adapter(ConnectionConfig(db_type="mysql", host="db.external.example", port=3306, database="prod"))
    my_adapter.connect()
    assert captured_engines[-1]["url"].host == "1.1.1.1"
    assert captured_engines[-1]["kw"]["poolclass"] is NullPool
    my_adapter.engine = None


def test_ssrf_http_endpoints_reject_blocked_targets() -> None:
    client = TestClient(app)

    for payload in (
        {"db_type": "postgres", "host": "127.0.0.1", "port": 5432, "user": "u", "database": "d", "role": "source"},
        {"db_type": "mysql", "host": "169.254.169.254", "port": 3306, "user": "u", "database": "d", "role": "source"},
        {"db_type": "postgres", "host": "localhost", "port": 5432, "user": "u", "database": "d", "role": "target"},
    ):
        resp = client.post("/api/test-connection", json=payload)
        assert resp.status_code == 400
        assert "blocked" in resp.json()["detail"].lower()

    mig = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "postgres", "host": "10.0.0.5", "port": 5432, "user": "u", "database": "d"},
            "target": {"db_type": "sqlite", "database": ":memory:"},
        },
    )
    assert mig.status_code == 400

    val = client.post(
        "/api/validate",
        json={
            "source": {"db_type": "postgres", "host": "metadata.google.internal", "port": 5432, "user": "u", "database": "d"},
            "target": {"db_type": "sqlite", "database": ":memory:"},
        },
    )
    assert val.status_code == 400

    m2 = client.post(
        "/api/mode2/create-sample-db",
        json={
            "server": {"db_type": "postgres", "host": "192.168.1.10", "port": 5432, "user": "u"},
            "database_name": "valid_demo_name",
        },
    )
    assert m2.status_code == 400


# ---------------------------------------------------------------------------
# B. Temporary Directory Isolation, Traversal Prevention & Safe Cleanup
# ---------------------------------------------------------------------------


def test_demo_workspace_isolation_traversal_and_abandoned_cleanup(tmp_path: Path) -> None:
    root = (tmp_path / "isolated_demos").resolve()
    mgr = DemoWorkspaceManager(root=root)

    ws_a1 = mgr.get_or_create("user-a", "session-11111111")
    ws_a2 = mgr.get_or_create("user-a", "session-22222222")
    ws_b1 = mgr.get_or_create("user-b", "session-11111111")

    assert ws_a1.path != ws_a2.path != ws_b1.path
    assert ws_a1.path.is_relative_to(root)
    assert "static" not in str(ws_a1.path).lower()

    # Cross-user and cross-session lookups blocked
    with pytest.raises(DemoWorkspaceAccessError):
        mgr.get_by_workspace_id(ws_a1.workspace_id, owner_user_id="user-b", session_id="session-11111111")
    with pytest.raises(DemoWorkspaceAccessError):
        mgr.get_by_workspace_id(ws_a1.workspace_id, owner_user_id="user-a", session_id="session-22222222")

    # Path traversal blocked
    for bad_name in ("../escape.db", "../../etc/passwd", "sub/file.db", "sub\\file.db", "bad\x00.db", ".."):
        with pytest.raises(DemoWorkspaceAccessError):
            mgr.resolve_child_path(ws_a1, bad_name)

    ok_child = mgr.resolve_child_path(ws_a1, "demo_source.db")
    ok_child.write_text("ok", encoding="utf-8")

    # Active workspace MUST NOT be deleted by abandoned cleanup or idle cleanup
    mgr.mark_job_started("user-a", "session-11111111")
    ws_a1.last_accessed_at = time.time() - 99999
    ws_b1.last_accessed_at = time.time() - 99999
    removed = mgr.cleanup_abandoned(max_idle_seconds=60)
    assert ws_b1.workspace_id in removed
    assert ws_a1.workspace_id not in removed
    assert ws_a1.path.exists()
    assert mgr.cleanup_session("user-a", "session-11111111", force_if_idle_only=True) is False
    mgr.mark_job_finished("user-a", "session-11111111")
    assert mgr.cleanup_session("user-a", "session-11111111", force_if_idle_only=True) is True
    assert not ws_a1.path.exists()


# ---------------------------------------------------------------------------
# C. Cross-User & Cross-Session Isolation Across Jobs, Results & History
# ---------------------------------------------------------------------------


def test_cross_user_isolation_for_jobs_results_demo_and_mode2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user_a = _make_user("alice@example.com", "Alice")
    user_b = _make_user("bob@example.com", "Bob")

    src_a = tmp_path / "src_a.db"
    tgt_a = tmp_path / "tgt_a.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_a)), include_problematic=False)

    current_holder: dict[str, Any] = {"user": user_a, "sess": _make_session(user_a)}
    from web import main as web_main_mod

    monkeypatch.setattr(
        web_main_mod,
        "resolve_session_and_user",
        lambda *_a, **_kw: (current_holder["sess"], current_holder["user"]),
    )

    client_a = TestClient(app)
    client_b = TestClient(app)

    # User A runs a Mode 1 migration
    mig_a = client_a.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_a)},
            "target": {"db_type": "sqlite", "database": str(tgt_a)},
            "app_mode": "mode1",
        },
    )
    assert mig_a.status_code == 200
    job_a_id = mig_a.json()["job_id"]
    for _ in range(50):
        st = client_a.get(f"/api/migrate/{job_a_id}").json()["status"]
        if st in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert client_a.get("/api/results").json()["has_results"] is True

    # Switch active session user to User B (even using a second client)
    current_holder["user"] = user_b
    current_holder["sess"] = _make_session(user_b)

    assert client_b.get(f"/api/migrate/{job_a_id}").status_code == 403
    res_b = client_b.get("/api/results").json()
    assert res_b["has_results"] is False
    assert res_b["results"] == []
    assert client_b.get("/api/manual-check").status_code == 404

    # Concurrent / cross-session Demo isolation (same or different user across separate cookies)
    current_holder["user"] = None
    current_holder["sess"] = None
    demo_client_1 = TestClient(app)
    demo_client_2 = TestClient(app)

    d1 = demo_client_1.post("/api/demo/start", json={"size": "small"}).json()
    d2 = demo_client_2.post("/api/demo/start", json={"size": "small"}).json()
    job_d1 = d1["job_id"]
    job_d2 = d2["job_id"]

    # Client 2 MUST NOT poll Client 1's demo job
    assert demo_client_2.get(f"/api/migrate/{job_d1}").status_code == 403

    for cl, jid in ((demo_client_1, job_d1), (demo_client_2, job_d2)):
        for _ in range(80):
            if cl.get(f"/api/migrate/{jid}").json()["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)

    mc1 = Path(demo_client_1.get("/api/results").json()["manual_check"]["source"]["resolved_path"])
    mc2 = Path(demo_client_2.get("/api/results").json()["manual_check"]["source"]["resolved_path"])
    assert mc1.exists() and mc2.exists()
    assert mc1.parent != mc2.parent

    # Resetting demo on Client 1 does NOT delete Client 2's temporary files or results
    assert demo_client_1.post("/api/demo/reset").status_code == 200
    assert not mc1.exists()
    assert mc2.exists()
    assert demo_client_2.get("/api/results").json()["has_results"] is True


# ---------------------------------------------------------------------------
# D. Server Restart Recovery & Idempotency & Concurrency & Legacy SQLite Import
# ---------------------------------------------------------------------------


def test_restart_recovery_idempotency_and_api_fallback() -> None:
    """Running jobs become INTERRUPTED; finished/failed remain unchanged; recovery is idempotent."""

    class _MemDB:
        def __init__(self, rows: list[MigrationHistory]) -> None:
            self.rows = rows
            self.commits = 0

        def execute(self, stmt):
            sql_text = str(stmt)
            if "WHERE migration_history.status =" in sql_text:
                matched = [r for r in self.rows if r.status == "RUNNING"]
            else:
                matched = list(self.rows)

            class _Res:
                def __init__(self, items):
                    self._items = items

                def scalars(self):
                    return self

                def all(self):
                    return self._items

            return _Res(matched)

        def commit(self) -> None:
            self.commits += 1

        def rollback(self) -> None:
            pass

    now = datetime.now(timezone.utc)
    user_id = uuid.uuid4()
    running_row = MigrationHistory(
        id=uuid.uuid4(),
        user_id=user_id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="postgres",
        target_db_type="mysql",
        source_db_name="src",
        target_db_name="tgt",
        status="RUNNING",
        started_at=now - timedelta(seconds=15),
        table_results=[],
    )
    success_row = MigrationHistory(
        id=uuid.uuid4(),
        user_id=user_id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="postgres",
        target_db_type="mysql",
        source_db_name="src",
        target_db_name="tgt",
        status="SUCCESS",
        started_at=now - timedelta(minutes=2),
        finished_at=now - timedelta(minutes=1),
        duration_ms=60000,
        table_results=[],
    )
    failed_row = MigrationHistory(
        id=uuid.uuid4(),
        user_id=user_id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="postgres",
        target_db_type="mysql",
        source_db_name="src",
        target_db_name="tgt",
        status="FAILED",
        started_at=now - timedelta(minutes=3),
        finished_at=now - timedelta(minutes=2),
        duration_ms=60000,
        error_summary="Original connection timeout",
        table_results=[],
    )

    mem_db = _MemDB([running_row, success_row, failed_row])
    rec1 = recover_interrupted_jobs(mem_db, interrupted_at=now, emit_audit=False)
    assert rec1["recovered_count"] == 1
    assert rec1["job_ids"] == [str(running_row.id)]
    assert running_row.status == "INTERRUPTED"
    assert running_row.finished_at == now
    assert running_row.error_summary == INTERRUPTED_EXPLANATION
    assert running_row.duration_ms is not None and running_row.duration_ms >= 15000
    assert success_row.status == "SUCCESS"
    assert failed_row.status == "FAILED"
    assert failed_row.error_summary == "Original connection timeout"

    # Second run is strictly idempotent
    rec2 = recover_interrupted_jobs(mem_db, interrupted_at=now + timedelta(seconds=5), emit_audit=False)
    assert rec2["recovered_count"] == 0
    assert running_row.status == "INTERRUPTED"


def test_concurrency_idempotency_and_no_shared_results_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Simultaneous users migrating and running demo do not collide, duplicate, or create shared JSON."""
    user_a = _make_user("conc_a@example.com", "Conc A")
    user_b = _make_user("conc_b@example.com", "Conc B")
    src_a = tmp_path / "c_src_a.db"
    tgt_a = tmp_path / "c_tgt_a.db"
    src_b = tmp_path / "c_src_b.db"
    tgt_b = tmp_path / "c_tgt_b.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_a)), include_problematic=False)
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_b)), include_problematic=False)

    sess_a = _make_session(user_a, "tok_conc_a")
    sess_b = _make_session(user_b, "tok_conc_b")
    from web import main as web_main_mod

    def _by_header_resolver(req, *_a, **_kw):
        hdr = req.headers.get("X-Test-User")
        if hdr == "A":
            return (sess_a, user_a)
        if hdr == "B":
            return (sess_b, user_b)
        return (None, None)

    monkeypatch.setattr(web_main_mod, "resolve_session_and_user", _by_header_resolver)

    def _run_user(tag: str, s_path: Path, t_path: Path) -> tuple[str, dict[str, Any]]:
        cl = TestClient(app)
        resp1 = cl.post(
            "/api/migrate",
            headers={"X-Test-User": tag, "Idempotency-Key": f"idem-{tag}"},
            json={
                "source": {"db_type": "sqlite", "database": str(s_path)},
                "target": {"db_type": "sqlite", "database": str(t_path)},
                "app_mode": "mode2",
            },
        )
        assert resp1.status_code == 200
        # Retry with same Idempotency-Key returns same job_id instead of spawning duplicate
        resp2 = cl.post(
            "/api/migrate",
            headers={"X-Test-User": tag, "Idempotency-Key": f"idem-{tag}"},
            json={
                "source": {"db_type": "sqlite", "database": str(s_path)},
                "target": {"db_type": "sqlite", "database": str(t_path)},
                "app_mode": "mode2",
            },
        )
        assert resp2.json()["job_id"] == resp1.json()["job_id"]
        assert resp2.json().get("deduplicated") is True

        jid = resp1.json()["job_id"]
        for _ in range(60):
            prog = cl.get(f"/api/migrate/{jid}", headers={"X-Test-User": tag}).json()
            if prog["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert prog["status"] == "completed"
        res = cl.get("/api/results", headers={"X-Test-User": tag}).json()
        return jid, res

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(_run_user, "A", src_a, tgt_a)
        fut_b = pool.submit(_run_user, "B", src_b, tgt_b)
        jid_a, res_a = fut_a.result(timeout=30)
        jid_b, res_b = fut_b.result(timeout=30)

    assert jid_a != jid_b
    assert res_a["target_database_name"] == str(tgt_a)
    assert res_b["target_database_name"] == str(tgt_b)
    assert not (tmp_path / "migration_results.json").exists()


def test_legacy_import_endpoint_owner_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only OWNER can invoke POST /api/history/import-legacy (USER/ADMIN get 403)."""
    from auth import rbac as rbac_mod

    user_u = _make_user("u@example.com", "U", role=ROLE_USER)
    user_a = _make_user("a@example.com", "A", role=ROLE_ADMIN)
    holder = {"u": user_u}
    monkeypatch.setattr(
        rbac_mod,
        "resolve_session_and_user",
        lambda *_a, **_kw: (_make_session(holder["u"]), holder["u"]),
    )
    client = TestClient(app)
    assert client.post("/api/history/import-legacy").status_code == 403
    holder["u"] = user_a
    assert client.post("/api/history/import-legacy").status_code == 403


def test_offline_postgres_history_adapter_isolation_and_logout_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offline verification of PostgresHistoryAdapter user scoping, legacy migration, and logout cleanup."""

    class _FakeScalarResult:
        def __init__(self, rows: list[MigrationHistory]) -> None:
            self._rows = rows

        def scalars(self) -> "_FakeScalarResult":
            return self

        def all(self) -> list[MigrationHistory]:
            return list(self._rows)

        def scalar_one_or_none(self) -> MigrationHistory | None:
            return self._rows[0] if self._rows else None

    class _FakePgDB:
        def __init__(self, store: dict[uuid.UUID, MigrationHistory]) -> None:
            self.store = store
            self.deleted_count = 0

        def __enter__(self) -> "_FakePgDB":
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def add(self, obj: MigrationHistory) -> None:
            self.store[obj.id] = obj

        def delete(self, obj: MigrationHistory) -> None:
            self.store.pop(obj.id, None)

        def commit(self) -> None:
            pass

        def rollback(self) -> None:
            pass

        def execute(self, stmt: Any) -> Any:
            params = stmt.compile().params
            vals = list(params.values())
            if stmt.__visit_name__ == "delete":
                uid = next((v for v in vals if isinstance(v, uuid.UUID)), None)
                removed = [k for k, r in self.store.items() if r.user_id == uid and r.mode == "MODE1"]
                for k in removed:
                    del self.store[k]

                class _DelRes:
                    rowcount = len(removed)

                return _DelRes()

            matched = list(self.store.values())
            uid = next((v for v in vals if isinstance(v, uuid.UUID)), None)
            if uid is not None:
                # Filter by matching user_id OR id
                by_id = [r for r in matched if r.id in vals and (r.user_id in vals or len(vals) == 1)]
                if len([v for v in vals if isinstance(v, uuid.UUID)]) >= 2:
                    matched = [r for r in matched if r.id in vals and r.user_id in vals]
                else:
                    matched = [r for r in matched if r.user_id == uid and r.mode == "MODE1"]
            return _FakeScalarResult(matched)

    shared_store: dict[uuid.UUID, MigrationHistory] = {}
    factory = lambda: _FakePgDB(shared_store)
    alice = _make_user("pg_a@example.com", "Alice")
    bob = _make_user("pg_b@example.com", "Bob")

    pg_alice = PostgresHistoryAdapter(factory, alice.id)
    pg_bob = PostgresHistoryAdapter(factory, bob.id)

    run1_id = str(uuid.uuid4())
    pg_alice.save_run(
        {
            "run_id": run1_id,
            "started_at": "2026-12-18T10:00:00+00:00",
            "ended_at": "2026-12-18T10:00:05+00:00",
            "duration_seconds": 5.0,
            "run_type": "Migrated and validated",
            "source": {"db_type": "postgres", "host": "db.secret.example", "port": 5432, "database": "src_a"},
            "target": {"db_type": "mysql", "host": "tgt.secret.example", "port": 3306, "database": "tgt_a", "created_by_app": True},
            "same_server": False,
            "summary": {"total_tables": 1, "transferred_correctly": 1, "partially_transferred": 0, "failed": 0, "success_pct": 100.0},
            "results": [{"table_name": "users", "status": "✅ Transferred correctly", "status_category": "correct", "source_rows": 10, "target_rows": 10, "error_message": "password=LeakMe99"}],
        }
    )

    assert len(pg_alice.list_runs()) == 1
    assert pg_bob.list_runs() == []
    assert pg_bob.get_run(run1_id) is None
    assert pg_bob.delete_run(run1_id) is False
    fetched = pg_alice.get_run(run1_id)
    assert fetched is not None
    assert fetched["source"]["host"] == ""
    assert "LeakMe99" not in str(fetched)

    # Restart fallback lookup via GET /api/migrate/{job_id}
    interrupted_id = uuid.uuid4()
    shared_store[interrupted_id] = MigrationHistory(
        id=interrupted_id,
        user_id=alice.id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="postgres",
        target_db_type="mysql",
        source_db_name="src",
        target_db_name="tgt",
        status="INTERRUPTED",
        error_summary=INTERRUPTED_EXPLANATION,
        started_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
        table_results=[],
    )
    from web import main as web_main_mod

    monkeypatch.setattr(web_main_mod, "get_session_factory", lambda: factory)
    monkeypatch.setattr(
        web_main_mod,
        "resolve_session_and_user",
        lambda *_a, **_kw: (_make_session(alice), alice),
    )
    cl = TestClient(app)
    r_interrupted = cl.get(f"/api/migrate/{interrupted_id}")
    assert r_interrupted.status_code == 200
    assert r_interrupted.json()["status"] == "interrupted"
    assert INTERRUPTED_EXPLANATION in (r_interrupted.json()["error"] or "")

    # Logout session cleanup wipes ONLY caller runtime state + idle demo folder
    ws_a = TENANT_MANAGER.demo_workspaces.get_or_create(str(alice.id), "sess-logout-a-12345")
    ws_b = TENANT_MANAGER.demo_workspaces.get_or_create(str(bob.id), "sess-logout-b-12345")
    ctx_a = TENANT_MANAGER.get_context(str(alice.id), "sess-logout-a-12345")
    ctx_a.last_source = ConnectionConfig(db_type="sqlite", database=":memory:")
    TENANT_MANAGER.clear_session(str(alice.id), "sess-logout-a-12345")
    assert not ws_a.path.exists()
    assert ws_b.path.exists()


# ---------------------------------------------------------------------------
# E. Live PostgreSQL E2E (Mode 1 PG History, Legacy Migration, Restart Recovery)
# ---------------------------------------------------------------------------


def test_phase8_live_postgres_history_recovery_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live platform_db: apply 0003 migration, Mode 1 PG history isolation, legacy migration, restart recovery."""
    db_url = _require_platform_db_or_skip()
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("SECRET_KEY", "phase8-test-secret")
    reload_settings()
    dispose_all_engines()

    run_migrations(db_url)
    try:
        engine = create_engine(db_url, poolclass=NullPool, future=True)
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

        with SessionLocal() as db:
            alice = _make_user("p8_alice@example.com", "P8 Alice", role=ROLE_OWNER)
            bob = _make_user("p8_bob@example.com", "P8 Bob", role=ROLE_USER)
            db.add_all([alice, bob])
            db.commit()

            # 1. Seed legacy SQLite history.db and verify safe PostgreSQL import (strips host/port & idempotent)
            legacy_db = tmp_path / "legacy_history.db"
            sqlite_store = SQLiteHistoryAdapter(legacy_db)
            legacy_run_id = str(uuid.uuid4())
            sqlite_store.save_run(
                {
                    "run_id": legacy_run_id,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "ended_at": datetime.now(timezone.utc).isoformat(),
                    "duration_seconds": 1.25,
                    "run_type": "Migrated and validated",
                    "source": {"db_type": "mysql", "host": "secret-legacy-host.internal", "port": 3306, "database": "legacy_src"},
                    "target": {"db_type": "postgres", "host": "secret-tgt-host.internal", "port": 5432, "database": "legacy_tgt", "created_by_app": True},
                    "same_server": False,
                    "summary": {"total_tables": 1, "transferred_correctly": 1, "partially_transferred": 0, "failed": 0, "success_pct": 100.0},
                    "results": [
                        {
                            "table_name": "orders",
                            "status": "✅ Transferred correctly",
                            "status_category": "correct",
                            "source_rows": 42,
                            "target_rows": 42,
                            "source_col_count": 3,
                            "target_col_count": 3,
                            "sample_checked": 42,
                            "sample_mismatches": 0,
                            "error_message": "",
                        }
                    ],
                }
            )
            imp1 = migrate_sqlite_history_to_postgres(db, owner_user_id=alice.id, sqlite_path=legacy_db)
            assert imp1 == {"imported": 1, "skipped": 0, "total": 1}
            imp2 = migrate_sqlite_history_to_postgres(db, owner_user_id=alice.id, sqlite_path=legacy_db)
            assert imp2 == {"imported": 0, "skipped": 1, "total": 1}

            # 2. Verify PostgresHistoryAdapter strict user isolation
            pg_alice = PostgresHistoryAdapter(SessionLocal, alice.id)
            pg_bob = PostgresHistoryAdapter(SessionLocal, bob.id)

            assert len(pg_alice.list_runs()) == 1
            assert pg_bob.list_runs() == []
            assert pg_bob.get_run(legacy_run_id) is None
            assert pg_bob.delete_run(legacy_run_id) is False

            fetched = pg_alice.get_run(legacy_run_id)
            assert fetched is not None
            assert fetched["source"]["host"] == ""
            assert fetched["source"]["port"] is None
            assert fetched["target"]["created_by_app"] is True

            # 3. Verify live PostgreSQL startup recovery on stuck RUNNING row
            stuck_id = uuid.uuid4()
            db.add(
                MigrationHistory(
                    id=stuck_id,
                    user_id=bob.id,
                    run_type="MIGRATE_AND_VALIDATE",
                    mode="MODE1",
                    source_db_type="sqlite",
                    target_db_type="sqlite",
                    source_db_name="s.db",
                    target_db_name="t.db",
                    status="RUNNING",
                    started_at=datetime.now(timezone.utc) - timedelta(seconds=10),
                    table_results=[],
                )
            )
            db.commit()

            rec = recover_interrupted_jobs(db, emit_audit=False)
            assert str(stuck_id) in rec["job_ids"]
            db.expire_all()
            recovered = db.get(MigrationHistory, stuck_id)
            assert recovered is not None
            assert recovered.status == "INTERRUPTED"
            assert recovered.error_summary == INTERRUPTED_EXPLANATION
        engine.dispose()
    finally:
        rollback_migrations(db_url)
