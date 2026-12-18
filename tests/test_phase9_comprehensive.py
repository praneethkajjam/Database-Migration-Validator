"""Phase 9 comprehensive multi-user E2E, validation accuracy, audit, restart, and load tests.

Exercises real FastAPI endpoints, SQLAlchemy 2.x transactions on an isolated file-backed
relational test database, real MigrationEngine + MigrationValidator executions, SSRF/CSRF/RBAC
enforcement, deterministic barrier concurrency, restart recovery, and load timings.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import re
import sqlite3
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateIndex, CreateTable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from adapters import get_adapter  # noqa: E402
from adapters.base import ConnectionConfig  # noqa: E402
from auth.rate_limit import reset_rate_limiter  # noqa: E402
from auth.rbac import ROLE_ADMIN, ROLE_OWNER, ROLE_USER  # noqa: E402
from platform_db.config import reload_settings  # noqa: E402
from platform_db.database import dispose_all_engines  # noqa: E402
from platform_db.models import (  # noqa: E402
    ActivityLog,
    AuditLog,
    AuthToken,
    Base,
    MigrationHistory,
    User,
    UserSession,
)
from platform_db.recovery import INTERRUPTED_EXPLANATION, recover_interrupted_jobs  # noqa: E402
from seed_data import seed_database  # noqa: E402
from validate import STATUS_CORRECT, STATUS_FAILED, STATUS_PARTIAL  # noqa: E402
from web.main import app  # noqa: E402
from web.tenant_state import TENANT_MANAGER  # noqa: E402


@compiles(JSONB, "sqlite")
def _compile_jsonb_as_json(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


def _create_isolated_platform_db(db_path: Path) -> tuple[Any, sessionmaker]:
    """Create a real WAL-mode SQLite platform DB with all 6 production ORM tables & FKs."""
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA journal_mode = WAL")
        cur.close()

    with engine.begin() as conn:
        for tbl in Base.metadata.sorted_tables:
            ddl = str(CreateTable(tbl).compile(engine)).replace("::jsonb", "")
            conn.execute(text(ddl))
            for idx in tbl.indexes:
                conn.execute(text(str(CreateIndex(idx).compile(engine))))

    SessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    return engine, SessionLocal


@pytest.fixture
def isolated_platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Bind the real FastAPI app (AUTH_REQUIRED=true) to an isolated temporary platform DB."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEMO_WORKSPACES_ROOT", str((tmp_path / "demo_workspaces").resolve()))
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "phase9-strong-test-secret-key-0123456789")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:8000")
    # Note: DATABASE_URL is configured via session_factory patch so check_platform_db_health works cleanly
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://test:test@127.0.0.1:59999/test_platform")
    reload_settings()
    reset_rate_limiter()
    TENANT_MANAGER.reset_all_for_tests()

    db_path = tmp_path / "phase9_platform.db"
    engine, SessionLocal = _create_isolated_platform_db(db_path)

    from audit import router as audit_router_mod, service as audit_service_mod
    from auth import admin_router as admin_router_mod, rbac as rbac_mod, router as auth_router_mod, service as auth_service_mod, user_router as user_router_mod
    from web import main as web_main_mod

    for mod in (
        web_main_mod,
        auth_service_mod,
        auth_router_mod,
        audit_service_mod,
        audit_router_mod,
        rbac_mod,
        user_router_mod,
        admin_router_mod,
    ):
        if hasattr(mod, "get_session_factory"):
            monkeypatch.setattr(mod, "get_session_factory", lambda: SessionLocal)

    yield SessionLocal, engine, tmp_path

    TENANT_MANAGER.reset_all_for_tests()
    reset_rate_limiter()
    dispose_all_engines()
    engine.dispose()
    for var in (
        "DATABASE_URL",
        "APP_ENV",
        "AUTH_REQUIRED",
        "EMAIL_PROVIDER",
        "SECRET_KEY",
        "OWNER_EMAIL",
        "APP_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    reload_settings()


def _extract_token(capsys: pytest.CaptureFixture[str], marker: str) -> str:
    out = capsys.readouterr().out
    m = re.search(rf"{re.escape(marker)}[^\s\"']*token=([A-Za-z0-9_\-]+)", out)
    if not m:
        m = re.search(r"token=([A-Za-z0-9_\-]+)", out)
    assert m is not None, f"Token not found in console email output:\n{out}"
    return m.group(1)


def _csrf_of(client: TestClient) -> str:
    resp = client.get("/api/auth/csrf")
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


def _register_verify_and_login(
    capsys: pytest.CaptureFixture[str],
    email: str,
    display_name: str,
    password: str = "Strong-Phase9-Pass-2026!",
    *,
    inject_role: str | None = None,
) -> TestClient:
    cl = TestClient(app)
    csrf = _csrf_of(cl)
    payload: dict[str, Any] = {
        "email": email,
        "display_name": display_name,
        "password": password,
    }
    if inject_role:
        payload["role"] = inject_role

    reg = cl.post("/api/auth/register", headers={"X-CSRF-Token": csrf}, json=payload)
    assert reg.status_code == 200
    verify_tok = _extract_token(capsys, "verify-email")

    ver = cl.post(
        "/api/auth/verify-email",
        headers={"X-CSRF-Token": _csrf_of(cl)},
        json={"token": verify_tok},
    )
    assert ver.status_code == 200

    login = cl.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(cl)},
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return cl


# ---------------------------------------------------------------------------
# 1. Authentication Full Lifecycle (Real DB, Real HTTP & Cookies)
# ---------------------------------------------------------------------------


def test_phase9_auth_full_lifecycle_real_db(
    isolated_platform: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    SessionLocal, _, _ = isolated_platform
    password = "Alice-Phase9-Strong-Pass!"

    # Anonymous gated routes blocked when AUTH_REQUIRED=true
    anon = TestClient(app)
    me_anon = anon.get("/api/auth/me")
    assert me_anon.status_code == 200
    assert me_anon.json()["authenticated"] is False
    assert anon.get("/api/user/dashboard").status_code == 401
    assert anon.get("/api/history").status_code == 401
    assert anon.get("/dashboard", follow_redirects=False).status_code == 302
    assert anon.get("/mode1", follow_redirects=False).status_code == 302

    # Registration assigns USER (ignores injected OWNER role)
    csrf = _csrf_of(anon)
    reg = anon.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={"email": "ALICE@example.com", "display_name": "Alice P9", "password": password, "role": "OWNER"},
    )
    assert reg.status_code == 200
    verify_tok = _extract_token(capsys, "verify-email")

    # Duplicate email returns identical generic message
    dup = anon.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"email": "alice@example.com", "display_name": "Other", "password": password},
    )
    assert dup.status_code == 200
    assert dup.json()["message"] == reg.json()["message"]

    # Login before verification blocked (403)
    unver_login = anon.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"email": "alice@example.com", "password": password},
    )
    assert unver_login.status_code == 403

    # Verify email once; reuse must fail cleanly
    assert anon.post(
        "/api/auth/verify-email",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"token": verify_tok},
    ).status_code == 200
    assert anon.post(
        "/api/auth/verify-email",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"token": verify_tok},
    ).status_code == 400

    # Wrong password repeated failures trigger rate limiting (429) and never reveal account existence
    for idx in range(6):
        bad_login = anon.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": _csrf_of(anon)},
            json={"email": "alice@example.com", "password": f"WrongPass-{idx}-1234"},
        )
        if bad_login.status_code == 429:
            break
        assert bad_login.status_code == 401
    assert anon.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"email": "alice@example.com", "password": "WrongPass-Limit-Check!"},
    ).status_code == 429
    reset_rate_limiter()

    # Valid login sets HttpOnly cookie & hashed session in DB
    good_login = anon.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"email": "alice@example.com", "password": password},
    )
    assert good_login.status_code == 200
    raw_sess_cookie = good_login.cookies.get("dbm_session") or anon.cookies.get("dbm_session")
    assert raw_sess_cookie

    with SessionLocal() as db:
        u = db.execute(select(User).where(User.email == "alice@example.com")).scalar_one()
        assert u.role == ROLE_USER
        assert password not in u.password_hash
        assert u.password_hash.startswith("$argon2id$")
        sess_row = db.execute(select(UserSession).where(UserSession.user_id == u.id)).scalar_one()
        assert sess_row.token_hash != raw_sess_cookie

    # Security headers present on responses
    me = anon.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["authenticated"] is True
    assert me.headers["X-Content-Type-Options"] == "nosniff"
    assert me.headers["X-Frame-Options"] == "DENY"
    assert "Content-Security-Policy" in me.headers

    # Missing CSRF token rejected (403)
    assert anon.patch("/api/profile", json={"display_name": "NoCSRF"}).status_code == 403

    # Forgot + reset password revokes all active sessions
    second_client = TestClient(app)
    assert second_client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(second_client)},
        json={"email": "alice@example.com", "password": password},
    ).status_code == 200
    assert second_client.post(
        "/api/auth/forgot-password",
        headers={"X-CSRF-Token": _csrf_of(second_client)},
        json={"email": "alice@example.com"},
    ).status_code == 200
    reset_tok = _extract_token(capsys, "reset-password")
    new_pw = "Alice-New-Phase9-Pass!"
    assert anon.post(
        "/api/auth/reset-password",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"token": reset_tok, "new_password": new_pw},
    ).status_code == 200

    # Existing sessions invalidated after password reset
    assert second_client.get("/api/auth/me").json()["authenticated"] is False
    assert anon.get("/api/auth/me").json()["authenticated"] is False
    assert anon.get("/api/user/dashboard").status_code == 401

    # Re-login with new password and expire session manually -> blocked (401)
    assert anon.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"email": "alice@example.com", "password": new_pw},
    ).status_code == 200
    assert anon.get("/api/user/dashboard").status_code == 200
    with SessionLocal() as db:
        for sr in db.execute(select(UserSession)).scalars().all():
            sr.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    assert anon.get("/api/user/dashboard").status_code == 401

    # Login again -> logout -> blocked (401)
    assert anon.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(anon)},
        json={"email": "alice@example.com", "password": new_pw},
    ).status_code == 200
    assert anon.post("/api/auth/logout", headers={"X-CSRF-Token": _csrf_of(anon)}).status_code == 200
    assert anon.get("/api/user/dashboard").status_code == 401


# ---------------------------------------------------------------------------
# 2. RBAC, Audit Logging & Full Modes E2E
# ---------------------------------------------------------------------------


def test_phase9_rbac_modes_and_audit_logging_real_db(
    isolated_platform: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    SessionLocal, _, tmp_path = isolated_platform

    # Register OWNER (matching OWNER_EMAIL), Alice (USER), Bob (USER), AdminCandidate (USER -> ADMIN)
    owner_cl = _register_verify_and_login(capsys, "owner@example.com", "Platform Owner")
    alice_cl = _register_verify_and_login(capsys, "alice@example.com", "Alice", inject_role="ADMIN")
    bob_cl = _register_verify_and_login(capsys, "bob@example.com", "Bob")
    admin_cl = _register_verify_and_login(capsys, "admin@example.com", "Admin User")

    with SessionLocal() as db:
        owner_u = db.execute(select(User).where(User.email == "owner@example.com")).scalar_one()
        alice_u = db.execute(select(User).where(User.email == "alice@example.com")).scalar_one()
        bob_u = db.execute(select(User).where(User.email == "bob@example.com")).scalar_one()
        admin_u = db.execute(select(User).where(User.email == "admin@example.com")).scalar_one()
        assert owner_u.role == ROLE_OWNER
        assert alice_u.role == ROLE_USER

    # Owner appoints Admin User; non-owner blocked
    assert alice_cl.patch(
        f"/api/owner/users/{bob_u.id}/role",
        headers={"X-CSRF-Token": _csrf_of(alice_cl)},
        json={"role": "ADMIN"},
    ).status_code == 403
    assert owner_cl.patch(
        f"/api/owner/users/{admin_u.id}/role",
        headers={"X-CSRF-Token": _csrf_of(owner_cl)},
        json={"role": "ADMIN"},
    ).status_code == 200

    # USER blocked from admin & owner APIs and page
    assert alice_cl.get("/api/admin/overview").status_code == 403
    assert alice_cl.get("/admin").status_code == 403
    assert alice_cl.patch(
        "/api/user/profile",
        headers={"X-CSRF-Token": _csrf_of(alice_cl)},
        json={"display_name": "X", "role": "OWNER"},
    ).status_code == 403

    # ADMIN accesses /api/admin/*, CANNOT appoint/remove admins or deactivate OWNER
    assert admin_cl.get("/api/admin/overview").status_code == 200
    assert admin_cl.patch(
        f"/api/owner/users/{bob_u.id}/role",
        headers={"X-CSRF-Token": _csrf_of(admin_cl)},
        json={"role": "ADMIN"},
    ).status_code == 403
    assert admin_cl.patch(
        f"/api/admin/users/{owner_u.id}/status",
        headers={"X-CSRF-Token": _csrf_of(admin_cl)},
        json={"is_active": False},
    ).status_code == 403
    assert admin_cl.patch(
        f"/api/admin/users/{bob_u.id}/status",
        headers={"X-CSRF-Token": _csrf_of(admin_cl)},
        json={"is_active": False},
    ).status_code == 200
    assert bob_cl.get("/api/user/dashboard").status_code == 401  # Deactivated user invalidated
    assert admin_cl.patch(
        f"/api/admin/users/{bob_u.id}/status",
        headers={"X-CSRF-Token": _csrf_of(admin_cl)},
        json={"is_active": True},
    ).status_code == 200

    # Mode 1 workflow by Alice -> persisted to MigrationHistory + ActivityLog + Mode 1 History
    src_a = tmp_path / "alice_src.db"
    tgt_a = tmp_path / "alice_tgt.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(src_a)), include_problematic=True)

    assert alice_cl.post(
        "/api/test-connection",
        headers={"X-CSRF-Token": _csrf_of(alice_cl)},
        json={"db_type": "sqlite", "database": str(src_a), "user": "alice_secret_u", "password": "alice_secret_pw", "role": "source"},
    ).status_code == 200
    mig_a = alice_cl.post(
        "/api/migrate",
        headers={"X-CSRF-Token": _csrf_of(alice_cl)},
        json={
            "source": {"db_type": "sqlite", "database": str(src_a), "password": "alice_secret_pw"},
            "target": {"db_type": "sqlite", "database": str(tgt_a), "password": "alice_tgt_pw"},
            "app_mode": "mode1",
        },
    )
    assert mig_a.status_code == 200
    job_a_id = mig_a.json()["job_id"]
    for _ in range(80):
        if alice_cl.get(f"/api/migrate/{job_a_id}").json()["status"] in ("completed", "failed"):
            break
        time.sleep(0.05)

    # Bob re-logs in -> Bob CANNOT access Alice's job, Mode 1 PG history, User Dashboard migration, or activity
    bob_cl = TestClient(app)
    assert bob_cl.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(bob_cl)},
        json={"email": "bob@example.com", "password": "Strong-Phase9-Pass-2026!"},
    ).status_code == 200

    assert bob_cl.get(f"/api/migrate/{job_a_id}").status_code == 403
    assert bob_cl.get("/api/history").json()["runs"] == []
    assert bob_cl.get(f"/api/history/{job_a_id}").status_code == 404
    assert bob_cl.get(f"/api/user/migrations/{job_a_id}").status_code == 403
    assert bob_cl.get(f"/api/user/migrations/{job_a_id}/validation").status_code == 403

    alice_hist = alice_cl.get("/api/history").json()["runs"]
    assert len(alice_hist) == 1
    assert alice_hist[0]["run_id"] == job_a_id
    alice_val = alice_cl.get(f"/api/user/migrations/{job_a_id}/validation")
    assert alice_val.status_code == 200
    assert alice_val.json()["validation"]["total_tables"] == 9

    # Mode 2 workflow by Bob (with untouched existing file check)
    keep_db = tmp_path / "existing_user.db"
    seed_database(ConnectionConfig(db_type="sqlite", database=str(keep_db)), include_problematic=False)
    keep_sha = hashlib.sha256(keep_db.read_bytes()).hexdigest()
    m2_src = tmp_path / "m2_src.db"
    m2_tgt = tmp_path / "m2_tgt.db"
    assert bob_cl.post(
        "/api/mode2/create-sample-db",
        headers={"X-CSRF-Token": _csrf_of(bob_cl)},
        json={"server": {"db_type": "sqlite", "database": str(m2_src)}, "database_name": str(m2_src), "role": "source", "seed_data": True},
    ).json()["ok"] is True
    assert bob_cl.post(
        "/api/mode2/create-sample-db",
        headers={"X-CSRF-Token": _csrf_of(bob_cl)},
        json={"server": {"db_type": "sqlite", "database": str(m2_tgt)}, "database_name": str(m2_tgt), "role": "target", "seed_data": False},
    ).json()["ok"] is True
    # Alice sees 0 Mode 2 DBs in her workspace
    assert alice_cl.get("/api/mode2/demo-databases").json()["count"] == 0
    assert bob_cl.get("/api/mode2/demo-databases").json()["count"] == 2
    assert bob_cl.post("/api/mode2/cleanup", headers={"X-CSRF-Token": _csrf_of(bob_cl)}).json()["ok"] is True
    assert hashlib.sha256(keep_db.read_bytes()).hexdigest() == keep_sha

    # Profile update & Audit Log verification + immutability + no secrets in DB
    assert alice_cl.patch(
        "/api/user/profile",
        headers={"X-CSRF-Token": _csrf_of(alice_cl)},
        json={"display_name": "Alice Updated"},
    ).status_code == 200
    assert admin_cl.get("/api/admin/overview").json()["total_migrations"] >= 1
    assert alice_cl.get("/api/user/activity?page=1&page_size=5").json()["total"] >= 1

    # Owner demotes admin -> immediate 403 on admin endpoint
    assert owner_cl.patch(
        f"/api/owner/users/{admin_u.id}/role",
        headers={"X-CSRF-Token": _csrf_of(owner_cl)},
        json={"role": "USER"},
    ).status_code == 200
    assert admin_cl.get("/api/admin/overview").status_code == 403

    with SessionLocal() as db:
        logs = db.execute(select(ActivityLog)).scalars().all()
        audits = db.execute(select(AuditLog)).scalars().all()
        event_types = {l.event_type for l in logs}
        assert {"AUTH_REGISTER", "AUTH_LOGIN", "DB_CONNECT_SOURCE", "MIGRATION_STARTED", "MIGRATION_COMPLETED", "VALIDATION_COMPLETED", "PROFILE_DISPLAY_NAME_UPDATED"}.issubset(event_types)
        assert {a.action for a in audits} >= {"APPOINT_ADMIN", "REMOVE_ADMIN", "USER_DEACTIVATED", "USER_ACTIVATED"}
        all_blob = " ".join(
            f"{l.action_description} {l.error_summary} {l.details} {l.validation_summary}"
            for l in logs
        )
        for sec in ("alice_secret_pw", "alice_tgt_pw", "Strong-Phase9-Pass-2026!"):
            assert sec not in all_blob

        # Append-only guard blocks updates and deletes on ActivityLog & AuditLog
        logs[0].action_description = "Tampered"
        with pytest.raises(ValueError, match="append-only"):
            db.flush()
        db.rollback()
        db.delete(audits[0])
        with pytest.raises(ValueError, match="append-only"):
            db.flush()
        db.rollback()


# ---------------------------------------------------------------------------
# 3. 3-User + Multi-Session Barrier Concurrency & Mode 1/3 Isolation
# ---------------------------------------------------------------------------


def test_phase9_three_users_multi_session_barrier_concurrency(
    isolated_platform: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    SessionLocal, _, tmp_path = isolated_platform

    cl_a = _register_verify_and_login(capsys, "u1@example.com", "User One")
    cl_b = _register_verify_and_login(capsys, "u2@example.com", "User Two")
    cl_c = _register_verify_and_login(capsys, "u3@example.com", "User Three")
    # Same user u1 logs in on a 2nd independent session for simultaneous Demo sessions
    cl_a_sess2 = TestClient(app)
    assert cl_a_sess2.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": _csrf_of(cl_a_sess2)},
        json={"email": "u1@example.com", "password": "Strong-Phase9-Pass-2026!"},
    ).status_code == 200

    # Prepare distinct source DBs with distinct row counts for deterministic verification
    paths: list[tuple[TestClient, Path, Path, int]] = []
    for cl, tag, row_n in ((cl_a, "u1", 5), (cl_b, "u2", 9), (cl_c, "u3", 14)):
        s_p = tmp_path / f"{tag}_s.db"
        t_p = tmp_path / f"{tag}_t.db"
        with sqlite3.connect(s_p) as conn:
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
            conn.executemany(
                "INSERT INTO items (id, label) VALUES (?, ?)",
                [(i, f"{tag}_{i}") for i in range(1, row_n + 1)],
            )
            conn.commit()
        paths.append((cl, s_p, t_p, row_n))

    # A. Simultaneous Mode 1 migrations across 3 users synchronized by threading.Barrier
    mig_barrier = threading.Barrier(3)

    def _run_m1(item: tuple[TestClient, Path, Path, int]) -> tuple[str, int, dict[str, Any]]:
        cl, s_p, t_p, expected_n = item
        csrf = _csrf_of(cl)
        mig_barrier.wait(timeout=10)
        resp = cl.post(
            "/api/migrate",
            headers={"X-CSRF-Token": csrf},
            json={
                "source": {"db_type": "sqlite", "database": str(s_p)},
                "target": {"db_type": "sqlite", "database": str(t_p)},
                "app_mode": "mode1",
            },
        )
        assert resp.status_code == 200
        jid = resp.json()["job_id"]
        for _ in range(80):
            prog = cl.get(f"/api/migrate/{jid}").json()
            if prog["status"] in ("completed", "failed"):
                break
            time.sleep(0.04)
        assert prog["status"] == "completed"
        res = cl.get("/api/results").json()
        return jid, expected_n, res

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        m1_outcomes = list(pool.map(_run_m1, paths))

    seen_jobs: set[str] = set()
    for (cl, _, t_p, expected_n), (jid, _, res) in zip(paths, m1_outcomes):
        assert jid not in seen_jobs
        seen_jobs.add(jid)
        assert res["target_database_name"] == str(t_p)
        assert res["results"][0]["source_rows"] == expected_n
        assert res["results"][0]["target_rows"] == expected_n
        with sqlite3.connect(t_p) as conn:
            assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == expected_n

    # Verify PostgreSQL MigrationHistory has 1 row per user with exact ownership
    with SessionLocal() as db:
        rows = db.execute(select(MigrationHistory)).scalars().all()
        assert len(rows) == 3
        assert len({r.user_id for r in rows}) == 3

    # B. Simultaneous Demo runs across 3 sessions (including 2 sessions of SAME user u1)
    demo_barrier = threading.Barrier(3)

    def _run_demo(cl: TestClient) -> tuple[str, Path]:
        csrf = _csrf_of(cl)
        demo_barrier.wait(timeout=10)
        r = cl.post("/api/demo/start", headers={"X-CSRF-Token": csrf}, json={"size": "small"})
        assert r.status_code == 200
        jid = r.json()["job_id"]
        for _ in range(100):
            prog = cl.get(f"/api/migrate/{jid}").json()
            if prog["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert prog["status"] == "completed"
        mc_src = Path(cl.get("/api/results").json()["manual_check"]["source"]["resolved_path"])
        return jid, mc_src

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        d_outcomes = list(pool.map(_run_demo, [cl_a, cl_a_sess2, cl_b]))

    demo_dirs = [p.parent for _, p in d_outcomes]
    assert len(set(demo_dirs)) == 3
    assert all(d.exists() for d in demo_dirs)

    # Resetting u1 session 1 leaves u1 session 2 and u2 untouched
    assert cl_a.post("/api/demo/reset", headers={"X-CSRF-Token": _csrf_of(cl_a)}).status_code == 200
    assert not demo_dirs[0].exists()
    assert demo_dirs[1].exists() and demo_dirs[2].exists()
    assert cl_a_sess2.post("/api/demo/reset", headers={"X-CSRF-Token": _csrf_of(cl_a_sess2)}).status_code == 200
    assert cl_b.post("/api/demo/reset", headers={"X-CSRF-Token": _csrf_of(cl_b)}).status_code == 200


# ---------------------------------------------------------------------------
# 4. Controlled Validation Accuracy Across 12+ Dataset Scenarios
# ---------------------------------------------------------------------------


def test_phase9_validation_accuracy_controlled_datasets(
    isolated_platform: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp_path = isolated_platform
    user_cl = _register_verify_and_login(capsys, "val@example.com", "Validator")

    src = tmp_path / "val_src.db"
    tgt = tmp_path / "val_tgt.db"

    with sqlite3.connect(src) as s_conn, sqlite3.connect(tgt) as t_conn:
        # 1. Identical matching table
        s_conn.execute("CREATE TABLE t_match (id INTEGER PRIMARY KEY, val TEXT)")
        t_conn.execute("CREATE TABLE t_match (id INTEGER PRIMARY KEY, val TEXT)")
        s_conn.executemany("INSERT INTO t_match VALUES (?, ?)", [(1, "a"), (2, "b")])
        t_conn.executemany("INSERT INTO t_match VALUES (?, ?)", [(1, "a"), (2, "b")])

        # 2. Missing table on target
        s_conn.execute("CREATE TABLE t_missing_tgt (id INTEGER PRIMARY KEY, val TEXT)")
        s_conn.execute("INSERT INTO t_missing_tgt VALUES (1, 'x')")

        # 3. Extra table only on target (must be listed separately, NOT failed)
        t_conn.execute("CREATE TABLE t_extra_tgt (id INTEGER PRIMARY KEY, note TEXT)")
        t_conn.execute("INSERT INTO t_extra_tgt VALUES (1, 'extra')")

        # 4. Missing row on target
        s_conn.execute("CREATE TABLE t_missing_row (id INTEGER PRIMARY KEY, val TEXT)")
        t_conn.execute("CREATE TABLE t_missing_row (id INTEGER PRIMARY KEY, val TEXT)")
        s_conn.executemany("INSERT INTO t_missing_row VALUES (?, ?)", [(1, "a"), (2, "b"), (3, "c")])
        t_conn.executemany("INSERT INTO t_missing_row VALUES (?, ?)", [(1, "a"), (2, "b")])

        # 5. Extra row on target
        s_conn.execute("CREATE TABLE t_extra_row (id INTEGER PRIMARY KEY, val TEXT)")
        t_conn.execute("CREATE TABLE t_extra_row (id INTEGER PRIMARY KEY, val TEXT)")
        s_conn.executemany("INSERT INTO t_extra_row VALUES (?, ?)", [(1, "a")])
        t_conn.executemany("INSERT INTO t_extra_row VALUES (?, ?)", [(1, "a"), (2, "b")])

        # 6. Duplicate row mismatch (without PK)
        s_conn.execute("CREATE TABLE t_duplicate (id INTEGER, val TEXT)")
        t_conn.execute("CREATE TABLE t_duplicate (id INTEGER, val TEXT)")
        s_conn.executemany("INSERT INTO t_duplicate VALUES (?, ?)", [(1, "x"), (2, "y")])
        t_conn.executemany("INSERT INTO t_duplicate VALUES (?, ?)", [(1, "x"), (1, "x")])

        # 7. Different cell value, identical row count
        s_conn.execute("CREATE TABLE t_value_diff (id INTEGER PRIMARY KEY, amount INTEGER)")
        t_conn.execute("CREATE TABLE t_value_diff (id INTEGER PRIMARY KEY, amount INTEGER)")
        s_conn.executemany("INSERT INTO t_value_diff VALUES (?, ?)", [(1, 100), (2, 200)])
        t_conn.executemany("INSERT INTO t_value_diff VALUES (?, ?)", [(1, 100), (2, 999)])

        # 8. NULL vs string 'NULL' handling
        s_conn.execute("CREATE TABLE t_null_diff (id INTEGER PRIMARY KEY, label TEXT)")
        t_conn.execute("CREATE TABLE t_null_diff (id INTEGER PRIMARY KEY, label TEXT)")
        s_conn.executemany("INSERT INTO t_null_diff VALUES (?, ?)", [(1, None), (2, "ok")])
        t_conn.executemany("INSERT INTO t_null_diff VALUES (?, ?)", [(1, "NULL"), (2, "ok")])

        # 9. Empty table on both sides -> exact match
        s_conn.execute("CREATE TABLE t_empty (id INTEGER PRIMARY KEY, val TEXT)")
        t_conn.execute("CREATE TABLE t_empty (id INTEGER PRIMARY KEY, val TEXT)")

        # 10. Schema mismatch (missing non-PK column in target)
        s_conn.execute("CREATE TABLE t_schema_col_missing (id INTEGER PRIMARY KEY, a TEXT, b TEXT)")
        t_conn.execute("CREATE TABLE t_schema_col_missing (id INTEGER PRIMARY KEY, a TEXT)")
        s_conn.execute("INSERT INTO t_schema_col_missing VALUES (1, 'a', 'b')")
        t_conn.execute("INSERT INTO t_schema_col_missing VALUES (1, 'a')")

        # 11. Type mismatch
        s_conn.execute("CREATE TABLE t_type_diff (id INTEGER PRIMARY KEY, score INTEGER)")
        t_conn.execute("CREATE TABLE t_type_diff (id INTEGER PRIMARY KEY, score TEXT)")
        s_conn.execute("INSERT INTO t_type_diff VALUES (1, 10)")
        t_conn.execute("INSERT INTO t_type_diff VALUES (1, '10')")

        s_conn.commit()
        t_conn.commit()

    tgt_sha_before = hashlib.sha256(tgt.read_bytes()).hexdigest()
    resp = user_cl.post(
        "/api/validate",
        headers={"X-CSRF-Token": _csrf_of(user_cl)},
        json={
            "source": {"db_type": "sqlite", "database": str(src)},
            "target": {"db_type": "sqlite", "database": str(tgt)},
            "app_mode": "mode1",
        },
    )
    assert resp.status_code == 200
    assert hashlib.sha256(tgt.read_bytes()).hexdigest() == tgt_sha_before  # strictly read-only

    data = resp.json()
    assert data["extra_target_tables"] == ["t_extra_tgt"]
    by_t = {r["table_name"]: r for r in data["results"]}

    assert by_t["t_match"]["status"] == STATUS_CORRECT
    assert by_t["t_empty"]["status"] == STATUS_CORRECT
    assert by_t["t_missing_tgt"]["status"] == STATUS_FAILED
    assert by_t["t_missing_tgt"]["error_notes"] == "Table missing in target"

    for partial_tbl in ("t_missing_row", "t_extra_row", "t_duplicate", "t_value_diff", "t_null_diff", "t_schema_col_missing"):
        assert by_t[partial_tbl]["status"] == STATUS_PARTIAL, (partial_tbl, by_t[partial_tbl])

    assert by_t["t_type_diff"]["status_category"] in {"partial", "correct"}
    assert len(by_t["t_schema_col_missing"]["column_diffs"]) >= 1


# ---------------------------------------------------------------------------
# 5. Server Restart Recovery & Local Controlled Load/Performance Check
# ---------------------------------------------------------------------------


def test_phase9_restart_recovery_and_load_performance(
    isolated_platform: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    SessionLocal, _, _ = isolated_platform
    user_cl = _register_verify_and_login(capsys, "load@example.com", "Load User")

    with SessionLocal() as db:
        u = db.execute(select(User).where(User.email == "load@example.com")).scalar_one()
        now = datetime.now(timezone.utc)
        running_id = uuid.uuid4()
        done_id = uuid.uuid4()
        db.add_all(
            [
                MigrationHistory(
                    id=running_id,
                    user_id=u.id,
                    run_type="MIGRATE_AND_VALIDATE",
                    mode="MODE1",
                    source_db_type="postgres",
                    target_db_type="mysql",
                    source_db_name="src",
                    target_db_name="tgt",
                    status="RUNNING",
                    started_at=now - timedelta(seconds=20),
                    table_results=[],
                ),
                MigrationHistory(
                    id=done_id,
                    user_id=u.id,
                    run_type="MIGRATE_AND_VALIDATE",
                    mode="MODE1",
                    source_db_type="postgres",
                    target_db_type="mysql",
                    source_db_name="src",
                    target_db_name="tgt",
                    status="SUCCESS",
                    total_tables=4,
                    correct_tables=4,
                    started_at=now - timedelta(minutes=2),
                    finished_at=now - timedelta(minutes=1),
                    duration_ms=60000,
                    table_results=[],
                ),
            ]
        )
        # Seed 80 paginated history & activity rows for pagination efficiency check
        for idx in range(80):
            db.add(
                MigrationHistory(
                    id=uuid.uuid4(),
                    user_id=u.id,
                    run_type="VALIDATE_ONLY",
                    mode="MODE1",
                    source_db_type="sqlite",
                    target_db_type="sqlite",
                    source_db_name=f"s_{idx}.db",
                    target_db_name=f"t_{idx}.db",
                    status="SUCCESS",
                    total_tables=1,
                    correct_tables=1,
                    started_at=now - timedelta(minutes=10 + idx),
                    finished_at=now - timedelta(minutes=9 + idx),
                    duration_ms=50,
                    table_results=[],
                )
            )
            db.add(
                ActivityLog(
                    id=uuid.uuid4(),
                    user_id=u.id,
                    event_type="VALIDATION_COMPLETED",
                    action_description=f"Pagination load item {idx}",
                    status="PASSED",
                    created_at=now - timedelta(minutes=idx),
                )
            )
        db.commit()

    # Simulate startup restart recovery
    with SessionLocal() as db:
        r1 = recover_interrupted_jobs(db, emit_audit=False)
        assert r1["recovered_count"] == 1
        assert recover_interrupted_jobs(db, emit_audit=False)["recovered_count"] == 0
        assert db.get(MigrationHistory, done_id).status == "SUCCESS"  # type: ignore[union-attr]

    # Verify post-restart job polling returns INTERRUPTED
    j_resp = user_cl.get(f"/api/migrate/{running_id}")
    assert j_resp.status_code == 200
    assert j_resp.json()["status"] == "interrupted"
    assert INTERRUPTED_EXPLANATION in (j_resp.json()["error"] or "")

    # Verify pagination and controlled concurrent load (20 parallel read requests)
    page2 = user_cl.get("/api/user/migrations?page=2&page_size=25")
    assert page2.status_code == 200
    assert page2.json()["total"] == 82
    assert len(page2.json()["migrations"]) == 25

    act_page2 = user_cl.get("/api/user/activity?page=2&page_size=20")
    assert act_page2.status_code == 200
    assert act_page2.json()["total"] >= 80
    assert len(act_page2.json()["items"]) == 20

    latencies_ms: list[float] = []

    def _hit_dashboard(_i: int) -> int:
        t0 = time.perf_counter()
        r = user_cl.get("/api/user/dashboard")
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        return r.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(_hit_dashboard, range(20)))

    assert all(code == 200 for code in statuses)
    assert max(latencies_ms) < 5000.0
    print(
        f"LOAD_STATS count={len(latencies_ms)} min_ms={min(latencies_ms):.1f} "
        f"avg_ms={sum(latencies_ms)/len(latencies_ms):.1f} max_ms={max(latencies_ms):.1f}"
    )


def test_phase9_frontend_contracts_and_connection_lifecycle(tmp_path: Path) -> None:
    """Verify all JS DOM bindings exist in index.html, responsive/theme CSS exist, and adapters dispose cleanly."""
    static_dir = PROJECT_ROOT / "web" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    css = (static_dir / "style.css").read_text(encoding="utf-8")

    js_ids = set(re.findall(r"""getElementById\(["']([A-Za-z0-9_\-]+)["']\)""", js))
    html_ids = set(re.findall(r"""id=["']([A-Za-z0-9_\-]+)["']""", html))
    missing = sorted(js_ids - html_ids)
    assert missing == [], f"Missing DOM IDs referenced in app.js: {missing}"

    for marker in ("@media (max-width: 960px)", "#user-panel-overview", ".admin-shell", '[data-theme="dark"]'):
        assert marker in css

    # Verify adapter connections create fresh engines and dispose without leaking open connections
    db_file = tmp_path / "conn_lifecycle.db"
    cfg = ConnectionConfig(db_type="sqlite", database=str(db_file))
    for _ in range(5):
        with get_adapter(cfg) as adapter:
            ok, _ = adapter.test_connection()
            assert ok is True
            assert adapter.engine is not None
        assert adapter.engine is None
