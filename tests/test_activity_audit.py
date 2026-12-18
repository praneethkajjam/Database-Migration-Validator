"""Tests for Phase 5 centralized activity tracking, audit logging, sanitization, and query APIs."""

from __future__ import annotations

import os
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from audit.sanitizer import sanitize_error_message, sanitize_metadata, sanitize_validation_summary
from audit.service import (
    log_activity,
    log_admin_audit,
    query_activity_logs,
    query_activity_stats,
    query_audit_logs,
)
from auth.rate_limit import reset_rate_limiter
from auth.rbac import ROLE_ADMIN, ROLE_OWNER, ROLE_USER, get_rbac_db, require_authenticated_user
from auth.service import login_user, logout_current_session, register_user, verify_email_token
from platform_db.config import PlatformSettings, normalize_database_url, reload_settings
from platform_db.database import dispose_all_engines, rollback_migrations, run_migrations
from platform_db.models import ActivityLog, AuditLog, User, UserSession
from web.main import app

DEFAULT_DOCKER_PLATFORM_DB_URL = (
    "postgresql+psycopg2://platform_migrator:platform_pass@localhost:5433/platform_db"
)


def _require_platform_db_or_skip() -> str:
    url = normalize_database_url(os.getenv("PLATFORM_TEST_DATABASE_URL") or DEFAULT_DOCKER_PLATFORM_DB_URL)
    assert url is not None
    try:
        eng = create_engine(url, connect_args={"connect_timeout": 2})
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return url
    except Exception as exc:
        pytest.skip(f"Local Docker platform_db not reachable on port 5433: {exc}")


class _MemoryStore:
    """In-memory store backing offline Phase 5 activity & audit integration tests."""

    def __init__(self) -> None:
        self.users: dict[uuid.UUID, User] = {}
        self.tokens: dict[uuid.UUID, object] = {}
        self.sessions: dict[uuid.UUID, UserSession] = {}
        self.activities: list[ActivityLog] = []
        self.audits: list[AuditLog] = []


class _FakeSession:
    def __init__(self, store: _MemoryStore) -> None:
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def add(self, obj) -> None:
        now = datetime.now(timezone.utc)
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "created_at", None) is None and hasattr(obj, "created_at"):
            obj.created_at = now
        if isinstance(obj, User):
            self.store.users[obj.id] = obj
        elif isinstance(obj, UserSession):
            self.store.sessions[obj.id] = obj
        elif isinstance(obj, ActivityLog):
            self.store.activities.append(obj)
        elif isinstance(obj, AuditLog):
            self.store.audits.append(obj)
        else:
            self.store.tokens[obj.id] = obj

    def get(self, model, pk):
        if model is User:
            return self.store.users.get(pk)
        if model is ActivityLog:
            return next((a for a in self.store.activities if a.id == pk), None)
        if model is AuditLog:
            return next((a for a in self.store.audits if a.id == pk), None)
        return None

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        return None

    def refresh(self, _obj) -> None:
        return None

    def close(self) -> None:
        return None

    def execute(self, stmt):
        sql_text = str(stmt)
        params = stmt.compile().params

        class _Res:
            def __init__(self, rows=None, rowcount=0):
                self._rows = list(rows or [])
                self.rowcount = rowcount

            def scalars(self):
                return self

            def all(self):
                return list(self._rows)

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

        if "FROM users" in sql_text:
            email = params.get("email_1")
            rows = [u for u in self.store.users.values() if (email is None or u.email == email)]
            return _Res(rows=rows)
        if "FROM auth_tokens" in sql_text:
            th = params.get("token_hash_1")
            rows = [t for t in self.store.tokens.values() if getattr(t, "token_hash", None) == th]
            return _Res(rows=rows)
        if sql_text.startswith("UPDATE sessions"):
            return _Res(rowcount=0)
        return _Res(rows=[])


def _make_user(email: str, name: str, role: str = ROLE_USER) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid.uuid4(),
        email=email.lower(),
        display_name=name,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$fake$fake",
        role=role,
        email_verified_at=now,
        is_active=True,
        created_at=now,
        updated_at=now,
    )


def _make_session(user: User) -> UserSession:
    now = datetime.now(timezone.utc)
    return UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=f"tok_{user.id}",
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )


@pytest.fixture(autouse=True)
def _cleanup_phase5(monkeypatch):
    reset_rate_limiter()
    yield
    app.dependency_overrides.clear()
    reset_rate_limiter()
    dispose_all_engines()
    for var in ("DATABASE_URL", "APP_ENV", "AUTH_REQUIRED", "OWNER_EMAIL", "EMAIL_PROVIDER", "SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    reload_settings()


# ---------------------------------------------------------------------------
# Offline Tests Covering Scenarios 1-16
# ---------------------------------------------------------------------------


def test_sanitizer_removes_credentials_uris_sql_values_and_forbidden_keys():
    """Requirement 12: credentials, URIs, SQL row values, and forbidden keys never enter logs."""
    raw_err = (
        "Connection failed for postgresql+psycopg2://alice:MySuperSecretPw99@db.internal:5432/prod_db; "
        "password=LeakPassword123; Bearer secret_jwt_token; "
        "INSERT INTO users VALUES ('secret@email.com', 'SensitiveRowData')"
    )
    scrubbed = sanitize_error_message(raw_err, "MySuperSecretPw99", "alice")
    assert scrubbed is not None
    for forbidden in ("MySuperSecretPw99", "LeakPassword123", "secret_jwt_token", "SensitiveRowData", "db.internal"):
        assert forbidden not in scrubbed
    assert "VALUES (***)" in scrubbed

    meta = sanitize_metadata(
        {
            "mode": "mode1",
            "password": "bad",
            "host": "10.0.0.5",
            "port": 5432,
            "username": "sa",
            "connection_string": "mysql://u:p@h/d",
            "rows": [{"ssn": "123-45-6789"}],
            "nested": {"token": "raw_tok", "safe_count": 42},
        },
        "bad",
    )
    assert meta == {"mode": "mode1", "nested": {"safe_count": 42}}

    val_sum = sanitize_validation_summary(
        {"total_tables": 3, "correct_tables": 2, "partial_tables": 1, "rows_processed": 500, "password": "x"}
    )
    assert val_sum == {"total_tables": 3, "correct_tables": 2, "partial_tables": 1, "rows_processed": 500}


def test_logging_exception_handling_never_crashes_caller(monkeypatch):
    """Requirement 13: broken logging DB/session never aborts migrations or auth."""
    def _boom():
        raise RuntimeError("logging database down")

    monkeypatch.setattr("audit.service.get_session_factory", _boom)
    result = log_activity(
        event_type="MIGRATION_COMPLETED",
        action_description="Test",
        status="FAILED",
        error_summary="password=SecretShouldNotCrash",
    )
    assert result is None

    audit_res = log_admin_audit(actor_user_id=uuid.uuid4(), action="APPOINT_ADMIN", target_user_id=uuid.uuid4())
    assert audit_res is None


def test_auth_events_logged_with_sanitized_fields(capsys, monkeypatch):
    """Requirements 1, 2, 3, 9: register, login success/fail, and logout record sanitized activity."""
    store = _MemoryStore()
    db = _FakeSession(store)
    settings = PlatformSettings(_env_file=None, APP_ENV="local", EMAIL_PROVIDER="console", SECRET_KEY="sec-key")

    register_user(
        db,
        email="alice@example.com",
        display_name="Alice",
        password="Alice-Strong-Pass-11!",
        ip_address="203.0.113.10",
        settings=settings,
    )
    tok = re.search(r"token=([A-Za-z0-9_\-]+)", capsys.readouterr().out).group(1)
    assert any(a.event_type == "AUTH_REGISTER" and a.status == "SUCCESS" for a in store.activities)

    verify_email_token(db, token=tok, ip_address="203.0.113.10", settings=settings)

    class _DummyResp:
        def set_cookie(self, **_kw):
            pass

        def delete_cookie(self, **_kw):
            pass

    class _DummyReq:
        cookies = {}
        headers = {"user-agent": "pytest"}
        client = type("C", (), {"host": "203.0.113.10"})()

    # Failed login
    with pytest.raises(Exception):
        login_user(
            db,
            request=_DummyReq(),
            response=_DummyResp(),
            email="alice@example.com",
            password="Wrong-Password-99!",
            ip_address="203.0.113.10",
            settings=settings,
        )
    assert any(a.event_type == "AUTH_LOGIN" and a.status == "FAILED" for a in store.activities)

    # Successful login + logout
    login_user(
        db,
        request=_DummyReq(),
        response=_DummyResp(),
        email="alice@example.com",
        password="Alice-Strong-Pass-11!",
        ip_address="203.0.113.10",
        settings=settings,
    )
    assert any(a.event_type == "AUTH_LOGIN" and a.status == "SUCCESS" for a in store.activities)

    alice = next(iter(store.users.values()))
    logout_current_session(
        db,
        session=_make_session(alice),
        user=alice,
        response=_DummyResp(),
        ip_address="203.0.113.10",
        settings=settings,
    )
    assert any(a.event_type == "AUTH_LOGOUT" and a.status == "SUCCESS" for a in store.activities)

    # Ensure plaintext IP and password never appear in logged records
    for a in store.activities:
        assert a.ip_hash != "203.0.113.10"
        blob = f"{a.action_description} {a.error_summary} {a.details}"
        assert "Alice-Strong-Pass-11!" not in blob
        assert "Wrong-Password-99!" not in blob
        assert "203.0.113.10" not in blob


def test_connection_migration_and_validation_endpoints_emit_activities(tmp_path, monkeypatch):
    """Requirements 4, 5, 6, 7, 8, 9, 12: SQLite connections, success/partial/failed migrations & validation."""
    captured: list[dict] = []

    def _capture_log(_db=None, **kwargs):
        from audit.sanitizer import sanitize_error_message, sanitize_metadata, sanitize_validation_summary

        captured.append(
            {
                **kwargs,
                "error_summary": sanitize_error_message(
                    kwargs.get("error_summary"), *(kwargs.get("explicit_secrets") or ())
                ),
                "details": sanitize_metadata(kwargs.get("details") or {}, *(kwargs.get("explicit_secrets") or ())),
                "validation_summary": sanitize_validation_summary(kwargs.get("validation_summary")),
            }
        )
        return uuid.uuid4()

    monkeypatch.setattr("web.main.log_activity", _capture_log)

    user_a = _make_user("usera@example.com", "User A")
    from web import main as web_main_mod

    monkeypatch.setattr(web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (_make_session(user_a), user_a))

    # Build source & target SQLite DBs
    src_db = tmp_path / "src.db"
    tgt_db = tmp_path / "tgt.db"
    with sqlite3.connect(src_db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.executemany("INSERT INTO items (id, name) VALUES (?, ?)", [(1, "a"), (2, "b"), (3, "c")])
        conn.commit()

    client = TestClient(app)

    # 1. Source/target connection tests (success + failure)
    assert (
        client.post(
            "/api/test-connection",
            json={"db_type": "sqlite", "database": str(src_db), "role": "source"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/test-connection",
            json={"db_type": "sqlite", "database": str(tmp_path / "missing.db"), "role": "source"},
        ).status_code
        == 200
    )
    conn_events = [e for e in captured if e["event_type"] == "DB_CONNECT_SOURCE"]
    assert [e["status"] for e in conn_events] == ["SUCCESS", "FAILED"]
    assert all(e["user_id"] == user_a.id and e["source_db_type"] == "sqlite" for e in conn_events)

    # 2. Successful migration + validation
    captured.clear()
    mig_res = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
            "app_mode": "mode1",
        },
    )
    assert mig_res.status_code == 200
    job_id = mig_res.json()["job_id"]
    for _ in range(50):
        st = client.get(f"/api/migrate/{job_id}").json()["status"]
        if st in ("completed", "failed"):
            break
        time.sleep(0.05)

    assert any(e["event_type"] == "MIGRATION_STARTED" and e["user_id"] == str(user_a.id) for e in captured)
    mig_done = next(e for e in captured if e["event_type"] == "MIGRATION_COMPLETED")
    assert mig_done["status"] == "SUCCESS"
    assert mig_done["tables_processed"] == 1
    assert mig_done["rows_processed"] == 3
    assert mig_done["validation_summary"]["correct_tables"] == 1

    # 3. Partial validation (break target row count and run Validate only)
    with sqlite3.connect(tgt_db) as conn:
        conn.execute("DELETE FROM items WHERE id = 3")
        conn.commit()
    captured.clear()
    val_res = client.post(
        "/api/validate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
            "app_mode": "mode1",
        },
    )
    assert val_res.status_code == 200
    val_done = next(e for e in captured if e["event_type"] == "VALIDATION_COMPLETED")
    assert val_done["status"] == "MISMATCHES"
    assert val_done["validation_summary"]["partial_tables"] == 1

    # 3b. Partial migration (one table succeeds, one pre-existing skipped table mismatches) -> PARTIAL
    with sqlite3.connect(src_db) as conn:
        conn.execute("CREATE TABLE items_ok (id INTEGER PRIMARY KEY, label TEXT)")
        conn.execute("INSERT INTO items_ok (id, label) VALUES (1, 'ok')")
        conn.commit()
    captured.clear()
    part_mig = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "sqlite", "database": str(src_db)},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
            "existing_table_policy": "skip",
            "app_mode": "mode1",
        },
    )
    assert part_mig.status_code == 200
    part_job_id = part_mig.json()["job_id"]
    for _ in range(50):
        st = client.get(f"/api/migrate/{part_job_id}").json()["status"]
        if st in ("completed", "failed"):
            break
        time.sleep(0.05)
    partial_done = next(e for e in captured if e["event_type"] == "MIGRATION_COMPLETED")
    assert partial_done["status"] == "PARTIAL"
    assert partial_done["validation_summary"]["correct_tables"] == 1
    assert partial_done["validation_summary"]["partial_tables"] == 1

    # 4. Failed validation logs FAILED even when exception occurs
    captured.clear()
    bad_val = client.post(
        "/api/validate",
        json={
            "source": {"db_type": "sqlite", "database": str(tmp_path / "missing_src.db")},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
            "app_mode": "mode1",
        },
    )
    assert bad_val.status_code == 400
    failed_val = next(e for e in captured if e["event_type"] == "VALIDATION_COMPLETED")
    assert failed_val["status"] == "FAILED"

    # 5. Failed migration logs FAILED with sanitized secrets
    captured.clear()
    real_get_adapter = web_main_mod.get_adapter

    def _failing_mysql_adapter(cfg, *args, **kwargs):
        if cfg.db_type == "mysql":
            raise RuntimeError(f"Access denied for {cfg.password}")
        return real_get_adapter(cfg, *args, **kwargs)

    monkeypatch.setattr(web_main_mod, "get_adapter", _failing_mysql_adapter)
    monkeypatch.setattr(web_main_mod, "fetch_server_fingerprint", lambda *_a, **_kw: None)
    bad_mig = client.post(
        "/api/migrate",
        json={
            "source": {"db_type": "mysql", "host": "93.184.216.34", "port": 3306, "user": "u", "password": "MySecretPassword!1", "database": "d"},
            "target": {"db_type": "sqlite", "database": str(tgt_db)},
            "app_mode": "mode1",
        },
    )
    assert bad_mig.status_code == 200
    bad_job_id = bad_mig.json()["job_id"]
    for _ in range(50):
        st = client.get(f"/api/migrate/{bad_job_id}").json()["status"]
        if st in ("completed", "failed"):
            break
        time.sleep(0.05)
    failed_mig = next(e for e in captured if e["event_type"] == "MIGRATION_COMPLETED")
    assert failed_mig["status"] == "FAILED"
    assert "MySecretPassword!1" not in (failed_mig["error_summary"] or "")


def test_activity_query_endpoints_immutability_filters_and_rbac(monkeypatch):
    """Requirements 10, 11, 14, 15, 16: USER isolation, ADMIN/OWNER access, immutability, pagination."""
    user_a = _make_user("a@example.com", "Alice", ROLE_USER)
    user_b = _make_user("b@example.com", "Bob", ROLE_USER)
    admin = _make_user("admin@example.com", "Admin", ROLE_ADMIN)
    owner = _make_user("owner@example.com", "Owner", ROLE_OWNER)

    now = datetime.now(timezone.utc)
    act_a1 = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_a.id,
        event_type="AUTH_LOGIN",
        action_description="User login",
        status="SUCCESS",
        created_at=now - timedelta(hours=3),
        details={},
    )
    act_a2 = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_a.id,
        event_type="MIGRATION_COMPLETED",
        action_description="Completed migration",
        source_db_type="sqlite",
        target_db_type="sqlite",
        status="PARTIAL",
        tables_processed=5,
        rows_processed=200,
        created_at=now - timedelta(hours=2),
        details={},
    )
    act_a3 = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_a.id,
        event_type="VALIDATION_COMPLETED",
        action_description="Validation passed",
        status="PASSED",
        created_at=now - timedelta(hours=1),
        details={},
    )
    act_b1 = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_b.id,
        event_type="DB_CONNECT_SOURCE",
        action_description="Tested source",
        source_db_type="postgres",
        status="FAILED",
        error_summary="connection refused",
        created_at=now,
        details={},
    )
    all_acts = [act_a1, act_a2, act_a3, act_b1]
    audit_row = AuditLog(
        id=uuid.uuid4(),
        actor_user_id=owner.id,
        action="APPOINT_ADMIN",
        target_user_id=admin.id,
        details={"new_role": "ADMIN"},
        created_at=now,
    )

    from audit import router as audit_router_mod

    def _mock_query_activity(_db, *, user_id=None, event_type=None, status=None, search=None, date_from=None, date_to=None, page=1, page_size=20, **_extra):
        rows = list(all_acts)
        if user_id is not None:
            rows = [r for r in rows if r.user_id == user_id]
        if event_type:
            rows = [r for r in rows if r.event_type == event_type.strip().upper()]
        if status:
            rows = [r for r in rows if r.status == status.strip().upper()]
        if date_from:
            rows = [r for r in rows if r.created_at >= date_from]
        if date_to:
            rows = [r for r in rows if r.created_at <= date_to]
        rows.sort(key=lambda r: r.created_at, reverse=True)
        total = len(rows)
        start = (page - 1) * page_size
        sliced = rows[start : start + page_size]
        from audit.service import activity_to_dict

        return {
            "items": [activity_to_dict(r) for r in sliced],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        }

    monkeypatch.setattr(audit_router_mod, "query_activity_logs", _mock_query_activity)
    monkeypatch.setattr(
        audit_router_mod,
        "query_activity_stats",
        lambda _db: {"total_events": len(all_acts), "total_audit_events": 1, "by_status": {}, "by_event_type": {}},
    )
    from audit.service import audit_to_dict

    monkeypatch.setattr(
        audit_router_mod,
        "query_audit_logs",
        lambda _db, **_kw: {"items": [audit_to_dict(audit_row)], "total": 1, "page": 1, "page_size": 20, "total_pages": 1},
    )

    store = _MemoryStore()
    store.activities.extend(all_acts)
    store.audits.append(audit_row)
    fake_db = _FakeSession(store)

    active_actor = {"user": user_a}
    app.dependency_overrides[require_authenticated_user] = lambda: (_make_session(active_actor["user"]), active_actor["user"])
    app.dependency_overrides[get_rbac_db] = lambda: fake_db
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    reload_settings()

    client = TestClient(app)

    # USER A sees ONLY own paginated activity (even if passing ?user_id=<Bob>)
    res_p1 = client.get(f"/api/user/activity?page=1&page_size=2&user_id={user_b.id}")
    assert res_p1.status_code == 200
    body_p1 = res_p1.json()
    assert body_p1["total"] == 3
    assert body_p1["total_pages"] == 2
    assert len(body_p1["items"]) == 2
    assert all(item["user_id"] == str(user_a.id) for item in body_p1["items"])

    # Invalid date rejected with 400
    assert client.get("/api/user/activity?date_from=not-a-date").status_code == 400

    # Cross-user activity lookup blocked with 403
    assert client.get(f"/api/user/activity/{act_b1.id}").status_code == 403
    assert client.get(f"/api/user/activity/{act_a1.id}").status_code == 200

    # USER blocked from ADMIN/OWNER monitoring endpoints
    assert client.get("/api/admin/activity").status_code == 403
    assert client.get("/api/admin/activity/stats").status_code == 403
    assert client.get("/api/admin/audit").status_code == 403

    # Immutability: USER and ADMIN/OWNER blocked from modifying/deleting logs
    assert client.delete(f"/api/user/activity/{act_a1.id}").status_code == 403
    assert client.patch(f"/api/user/activity/{act_a1.id}").status_code == 403

    # ADMIN accesses platform-wide activity, filters, stats, and audit
    active_actor["user"] = admin
    assert client.get("/api/admin/activity").json()["total"] == 4
    filtered = client.get(f"/api/admin/activity?user_id={user_b.id}&status=FAILED").json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["id"] == str(act_b1.id)
    assert client.get("/api/admin/activity/stats").json()["total_events"] == 4
    assert client.get("/api/admin/audit").json()["total"] == 1
    assert client.delete(f"/api/admin/activity/{act_a1.id}").status_code == 403

    # OWNER accesses platform monitoring
    active_actor["user"] = owner
    assert client.get("/api/admin/activity").status_code == 200
    assert client.get("/api/admin/audit").status_code == 200


# ---------------------------------------------------------------------------
# Live PostgreSQL End-to-End Phase 5 Verification (skipped when platform_db offline)
# ---------------------------------------------------------------------------


def test_phase5_live_postgres_migrations_and_activity_immutability(monkeypatch, capsys):
    """Live platform_db: apply 0002 migration, log & query real rows, block ORM mutation/deletion."""
    db_url = _require_platform_db_or_skip()
    dispose_all_engines()
    rollback_migrations("base", database_url=db_url)
    run_migrations("head", database_url=db_url)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "phase5-e2e-secret-key-at-least-32-bytes")
    reload_settings()

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    try:
        client = TestClient(app)
        csrf = client.get("/api/auth/csrf").json()["csrf_token"]
        client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": "owner@example.com", "display_name": "Owner", "password": "Owner-Strong-Pass-11!"},
        )
        tok = re.search(r"token=([A-Za-z0-9_\-]+)", capsys.readouterr().out).group(1)
        client.post("/api/auth/verify-email", headers={"X-CSRF-Token": csrf}, json={"token": tok})
        lres = client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf},
            json={"email": "owner@example.com", "password": "Owner-Strong-Pass-11!"},
        )
        assert lres.status_code == 200

        with SessionLocal() as db:
            rows = db.execute(select(ActivityLog)).scalars().all()
            assert len(rows) >= 3
            stats = query_activity_stats(db)
            assert stats["total_events"] >= 3
            paginated = query_activity_logs(db, page=1, page_size=2)
            assert len(paginated["items"]) == 2
            assert query_audit_logs(db)["total"] == 0

            # ORM immutability guard blocks modification & deletion
            rows[0].status = "TAMPERED"
            with pytest.raises(ValueError, match="append-only"):
                db.flush()
            db.rollback()

            db.delete(rows[0])
            with pytest.raises(ValueError, match="append-only"):
                db.flush()
            db.rollback()
    finally:
        dispose_all_engines()
        rollback_migrations("base", database_url=db_url)
        engine.dispose()
