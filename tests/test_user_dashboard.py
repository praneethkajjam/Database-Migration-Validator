"""Tests for Phase 7 User Dashboard, profile isolation, migration/validation views, and RBAC."""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from audit.service import activity_to_dict
from auth.rate_limit import reset_rate_limiter
from auth.rbac import ROLE_ADMIN, ROLE_OWNER, ROLE_USER, get_rbac_db, require_authenticated_user
from auth.security import hash_password
from platform_db.config import normalize_database_url, reload_settings
from platform_db.database import dispose_all_engines, rollback_migrations, run_migrations
from platform_db.models import ActivityLog, AuthToken, MigrationHistory, User, UserSession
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


class _UserDashDB:
    """In-memory DB double supporting Phase 7 User Dashboard queries and ownership checks."""

    def __init__(
        self,
        users: list[User],
        migrations: list[MigrationHistory],
        activities: list[ActivityLog],
    ) -> None:
        self.users: dict[uuid.UUID, User] = {u.id: u for u in users}
        self.migrations: dict[uuid.UUID, MigrationHistory] = {m.id: m for m in migrations}
        self.activities: dict[uuid.UUID, ActivityLog] = {a.id: a for a in activities}
        self.tokens: list[AuthToken] = []

    def get(self, model, pk):
        if model is User:
            return self.users.get(pk)
        if model is MigrationHistory:
            return self.migrations.get(pk)
        if model is ActivityLog:
            return self.activities.get(pk)
        return None

    def add(self, obj) -> None:
        now = datetime.now(timezone.utc)
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "created_at", None) is None and hasattr(obj, "created_at"):
            obj.created_at = now
        if isinstance(obj, User):
            self.users[obj.id] = obj
        elif isinstance(obj, MigrationHistory):
            self.migrations[obj.id] = obj
        elif isinstance(obj, ActivityLog):
            self.activities[obj.id] = obj
        elif isinstance(obj, AuthToken):
            self.tokens.append(obj)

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
            def __init__(self, rows=None, scalar_val=None, rowcount=0):
                self._rows = list(rows or [])
                self._scalar = scalar_val
                self.rowcount = rowcount

            def scalars(self):
                return self

            def all(self):
                return list(self._rows)

            def scalar(self):
                return self._scalar

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

        if sql_text.startswith("UPDATE "):
            return _Res(rowcount=0)

        if "GROUP BY migration_history.status" in sql_text:
            uid = params.get("user_id_1")
            grouped: dict[str, list[MigrationHistory]] = {}
            for m in self.migrations.values():
                if uid is None or m.user_id == uid:
                    grouped.setdefault(m.status, []).append(m)
            out = [
                (
                    st,
                    len(items),
                    sum(int(i.total_tables or 0) for i in items),
                    sum(int(i.rows_processed or 0) for i in items),
                )
                for st, items in grouped.items()
            ]
            return _Res(rows=out)

        if "FROM migration_history" in sql_text:
            uid = params.get("user_id_1")
            rows = sorted(
                (m for m in self.migrations.values() if uid is None or m.user_id == uid),
                key=lambda m: m.started_at,
                reverse=True,
            )
            return _Res(rows=rows)

        if "FROM users" in sql_text:
            email = params.get("email_1")
            rows = [u for u in self.users.values() if (email is None or u.email == email)]
            return _Res(rows=rows)

        return _Res(rows=[])


def _make_user(email: str, name: str, role: str = ROLE_USER, raw_password: str = "User-Pass-123!") -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid.uuid4(),
        email=email.lower(),
        display_name=name,
        password_hash=hash_password(raw_password),
        role=role,
        email_verified_at=now,
        is_active=True,
        last_login_at=now,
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
def _cleanup_phase7(monkeypatch):
    reset_rate_limiter()
    yield
    app.dependency_overrides.clear()
    reset_rate_limiter()
    dispose_all_engines()
    for var in ("DATABASE_URL", "APP_ENV", "AUTH_REQUIRED", "OWNER_EMAIL", "EMAIL_PROVIDER", "SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    reload_settings()


def test_user_dashboard_profile_migrations_validation_activity_and_isolation(monkeypatch, capsys):
    """Cover all Phase 7 requirements: Profile guards, Migration History, Validation Details, Activity & BOLA/IDOR."""
    alice = _make_user("alice@example.com", "Alice User", ROLE_USER, "Alice-Secret-99!")
    bob = _make_user("bob@example.com", "Bob User", ROLE_USER, "Bob-Secret-99!")
    admin = _make_user("admin@example.com", "Admin Ops", ROLE_ADMIN, "Admin-Secret-99!")
    owner = _make_user("owner@example.com", "Owner Boss", ROLE_OWNER, "Owner-Secret-99!")

    now = datetime.now(timezone.utc)
    alice_mig_1 = MigrationHistory(
        id=uuid.uuid4(),
        user_id=alice.id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="mysql",
        target_db_type="postgres",
        source_db_name="alice_src",
        target_db_name="alice_tgt",
        same_server=False,
        status="SUCCESS",
        total_tables=2,
        correct_tables=2,
        partial_tables=0,
        failed_tables=0,
        rows_processed=500,
        started_at=now - timedelta(hours=2),
        finished_at=now - timedelta(hours=2) + timedelta(seconds=3),
        duration_ms=3000,
        table_results=[
            {
                "table_name": "orders",
                "status": "Correct",
                "source_rows": 500,
                "target_rows": 500,
                "schema_status": "matched",
                "password": "LEAKED_PASSWORD_SHOULD_STRIP",
                "rows": [{"ssn": "123"}],
            }
        ],
    )
    alice_mig_2 = MigrationHistory(
        id=uuid.uuid4(),
        user_id=alice.id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="sqlite",
        target_db_type="postgres",
        source_db_name="al_sqlite",
        target_db_name="al_pg",
        same_server=False,
        status="PARTIAL",
        total_tables=3,
        correct_tables=2,
        partial_tables=1,
        failed_tables=0,
        rows_processed=240,
        started_at=now - timedelta(hours=1),
        finished_at=now - timedelta(hours=1) + timedelta(seconds=2),
        duration_ms=2000,
        table_results=[
            {
                "table_name": "items",
                "status": "Partial",
                "source_rows": 240,
                "target_rows": 238,
                "error_summary": "2 rows differ; connection postgresql://u:TopSecretPass@10.0.0.5:5432/db",
            }
        ],
    )
    alice_mig_3 = MigrationHistory(
        id=uuid.uuid4(),
        user_id=alice.id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE2",
        source_db_type="postgres",
        target_db_type="mssql",
        source_db_name="al_pg_src",
        target_db_name="al_ms_tgt",
        status="FAILED",
        total_tables=1,
        correct_tables=0,
        partial_tables=0,
        failed_tables=1,
        rows_processed=0,
        started_at=now - timedelta(minutes=20),
        duration_ms=400,
        table_results=[],
    )
    bob_mig = MigrationHistory(
        id=uuid.uuid4(),
        user_id=bob.id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="oracle",
        target_db_type="postgres",
        source_db_name="bob_secret_db",
        target_db_name="bob_tgt",
        status="SUCCESS",
        total_tables=5,
        correct_tables=5,
        rows_processed=1000,
        started_at=now - timedelta(minutes=10),
        duration_ms=1500,
        table_results=[{"table_name": "bob_payroll", "status": "Correct", "source_rows": 1000, "target_rows": 1000}],
    )

    alice_act = ActivityLog(
        id=uuid.uuid4(),
        user_id=alice.id,
        event_type="DB_CONNECT_SOURCE",
        action_description="Tested source connection (mysql)",
        source_db_type="mysql",
        status="SUCCESS",
        duration_ms=18,
        details={},
        created_at=now - timedelta(minutes=15),
    )
    bob_act = ActivityLog(
        id=uuid.uuid4(),
        user_id=bob.id,
        event_type="DB_CONNECT_TARGET",
        action_description="Tested target connection (postgres)",
        target_db_type="postgres",
        status="FAILED",
        error_summary="connection refused",
        details={},
        created_at=now - timedelta(minutes=5),
    )

    all_acts = [alice_act, bob_act]
    fake_db = _UserDashDB([alice, bob, admin, owner], [alice_mig_1, alice_mig_2, alice_mig_3, bob_mig], all_acts)

    # Wire real filtering over all_acts in auth.user_router and audit.router
    def _query_user_acts(
        _db,
        *,
        user_id=None,
        event_type=None,
        event_types=None,
        status=None,
        search=None,
        date_from=None,
        date_to=None,
        page=1,
        page_size=20,
        **_extra,
    ):
        rows = list(fake_db.activities.values())
        if user_id is not None:
            rows = [r for r in rows if r.user_id == user_id]
        if event_type:
            rows = [r for r in rows if r.event_type == event_type.strip().upper()]
        elif event_types:
            rows = [r for r in rows if r.event_type in event_types]
        if status:
            rows = [r for r in rows if r.status == status.strip().upper()]
        if search and search.strip():
            q = search.strip().lower()
            rows = [r for r in rows if q in (r.action_description or "").lower() or q in (r.event_type or "").lower()]
        rows.sort(key=lambda r: r.created_at, reverse=True)
        total = len(rows)
        start = (page - 1) * page_size
        return {
            "items": [activity_to_dict(r) for r in rows[start : start + page_size]],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        }

    monkeypatch.setattr("auth.user_router.query_activity_logs", _query_user_acts)
    monkeypatch.setattr("audit.router.query_activity_logs", _query_user_acts)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    reload_settings()

    # Unauthenticated check: /dashboard redirects 302 -> /login; APIs return 401
    anon_client = TestClient(app)
    dash_redir = anon_client.get("/dashboard", follow_redirects=False)
    assert dash_redir.status_code == 302
    assert dash_redir.headers["location"] == "/login"
    for ep in (
        "/api/user/dashboard",
        "/api/user/profile",
        "/api/user/migrations",
        f"/api/user/migrations/{alice_mig_1.id}",
        f"/api/user/migrations/{alice_mig_1.id}/validation",
        "/api/user/activity",
    ):
        assert anon_client.get(ep).status_code == 401

    # Authenticated as Alice (USER)
    active_actor = {"user": alice}
    app.dependency_overrides[require_authenticated_user] = lambda: (_make_session(active_actor["user"]), active_actor["user"])
    app.dependency_overrides[get_rbac_db] = lambda: fake_db
    client = TestClient(app)

    # 1. Profile retrieval & valid edit (display_name)
    prof = client.get("/api/user/profile")
    assert prof.status_code == 200
    assert prof.json()["profile"]["email"] == "alice@example.com"
    assert "password_hash" not in prof.text

    activity_count_before_reads = len(fake_db.activities)

    # Overview dashboard reads should not generate audit log noise
    dash = client.get("/api/user/dashboard")
    assert dash.status_code == 200
    d_json = dash.json()
    assert d_json["summary"]["total_migrations"] == 3
    assert d_json["summary"]["successful_migrations"] == 1
    assert d_json["summary"]["failed_migrations"] == 1
    assert d_json["summary"]["partial_migrations"] == 1
    assert d_json["summary"]["total_tables_processed"] == 6
    assert all(m["user_id"] == str(alice.id) for m in d_json["recent_migrations"])
    assert len(fake_db.activities) == activity_count_before_reads

    # Valid profile update
    upd_ok = client.patch("/api/user/profile", json={"display_name": "Alice Updated"})
    assert upd_ok.status_code == 200
    assert upd_ok.json()["profile"]["display_name"] == "Alice Updated"
    assert alice.display_name == "Alice Updated"
    # Profile update wrote sanitized audit activity
    assert any(a.event_type == "PROFILE_DISPLAY_NAME_UPDATED" and a.user_id == alice.id for a in fake_db.activities.values())

    # Invalid profile updates rejected
    assert client.patch("/api/user/profile", json={"display_name": "   "}).status_code == 400
    assert client.patch("/api/user/profile", json={"display_name": "x" * 61}).status_code == 400
    assert client.patch("/api/user/profile", json={}).status_code == 400
    assert client.patch("/api/user/profile", json={"unknown_prop": "1"}).status_code == 400

    # Role & protected field modifications strictly rejected with 403
    assert client.patch("/api/user/profile", json={"display_name": "Hacker", "role": "ADMIN"}).status_code == 403
    assert client.patch("/api/user/profile", json={"display_name": "Hacker", "role": "OWNER"}).status_code == 403
    assert client.patch("/api/user/profile", json={"is_active": False}).status_code == 403
    assert client.patch("/api/user/profile", json={"email_verified_at": "2026-01-01T00:00:00Z"}).status_code == 403
    assert alice.role == ROLE_USER

    # Duplicate email handling via PATCH /api/user/profile
    assert (
        client.patch(
            "/api/user/profile",
            json={"email": "bob@example.com", "current_password": "Alice-Secret-99!"},
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/user/profile",
            json={"email": "alice.new@example.com"},  # missing current_password
        ).status_code
        == 400
    )
    ce_ok = client.patch(
        "/api/user/profile",
        json={"email": "alice.new@example.com", "current_password": "Alice-Secret-99!"},
    )
    assert ce_ok.status_code == 200
    capsys.readouterr()

    # 2. Personal Migration History: pagination, sort, status filter, no Bob leakage
    migs_p1 = client.get(f"/api/user/migrations?page=1&page_size=2&user_id={bob.id}")
    assert migs_p1.status_code == 200
    mp1 = migs_p1.json()
    assert mp1["total"] == 3
    assert mp1["total_pages"] == 2
    assert len(mp1["migrations"]) == 2
    assert all(m["user_id"] == str(alice.id) for m in mp1["migrations"])
    assert "bob_secret_db" not in migs_p1.text

    migs_asc = client.get("/api/user/migrations?sort=asc").json()["migrations"]
    assert migs_asc[0]["id"] == str(alice_mig_1.id)
    assert client.get("/api/user/migrations?status=FAILED").json()["total"] == 1
    assert client.get("/api/user/migrations?status=INVALID_STATUS").status_code == 400
    assert client.get("/api/user/migrations?sort=sideways").status_code == 400

    # 3. Migration detail & Validation details + secret sanitization + BOLA/IDOR block
    val_1 = client.get(f"/api/user/migrations/{alice_mig_1.id}/validation")
    assert val_1.status_code == 200
    v1_data = val_1.json()["validation"]
    assert v1_data["overall_status"] == "PASSED"
    assert v1_data["tables"][0]["table_name"] == "orders"
    assert "LEAKED_PASSWORD_SHOULD_STRIP" not in val_1.text
    assert "ssn" not in val_1.text

    val_2 = client.get(f"/api/user/migrations/{alice_mig_2.id}/validation")
    assert val_2.status_code == 200
    assert val_2.json()["validation"]["overall_status"] == "MISMATCHES"
    assert "TopSecretPass" not in val_2.text

    # Alice CANNOT access Bob's migration or Bob's validation (403 BOLA check); nonexistent UUID -> 404
    assert client.get(f"/api/user/migrations/{bob_mig.id}").status_code == 403
    assert client.get(f"/api/user/migrations/{bob_mig.id}/validation").status_code == 403
    assert client.get(f"/api/user/migrations/{uuid.uuid4()}").status_code == 404

    # 4. User Activity isolation
    acts = client.get(f"/api/user/activity?category=database&user_id={bob.id}")
    assert acts.status_code == 200
    assert acts.json()["total"] == 1
    assert acts.json()["items"][0]["id"] == str(alice_act.id)
    assert client.get(f"/api/user/activity/{bob_act.id}").status_code == 403
    assert client.get(f"/api/user/activity/{alice_act.id}").status_code == 200

    # 5. RBAC preservation: USER cannot access Admin/Owner APIs; ADMIN & OWNER still can
    assert client.get("/api/admin/overview").status_code == 403
    assert client.get("/api/owner/admins").status_code == 403

    active_actor["user"] = admin
    assert client.get("/api/admin/users").status_code == 200
    assert client.get("/api/owner/admins").status_code == 403

    active_actor["user"] = owner
    assert client.get("/api/owner/admins").status_code == 200


def test_user_dashboard_ui_and_no_admin_exposure():
    """Verify User Dashboard HTML/JS structure, 5 navigation tabs, and zero admin exposure."""
    client = TestClient(app)
    html = client.get("/").text
    js = client.get("/static/app.js").text

    for marker in (
        'id="btn-nav-user-dashboard"',
        'id="user-view"',
        'id="user-nav-overview"',
        'id="user-nav-profile"',
        'id="user-nav-migrations"',
        'id="user-nav-validation"',
        'id="user-nav-activity"',
        'id="user-panel-overview"',
        'id="user-panel-profile"',
        'id="user-panel-migrations"',
        'id="user-panel-validation"',
        'id="user-panel-activity"',
        'id="user-loading"',
        'id="user-alert"',
        'id="user-val-empty"',
    ):
        assert marker in html

    # Ensure no admin navigation or owner controls exist inside #user-view
    user_start = html.index('id="user-view"')
    admin_start = html.index('id="admin-view"')
    user_html = html[user_start:admin_start]
    assert "/api/admin" not in user_html
    assert "Administrator Management" not in user_html
    assert "showUserDashboard(" in js


def test_user_dashboard_live_postgres_end_to_end(monkeypatch, capsys):
    """Live platform_db E2E: register/login, seed MigrationHistory, query dashboard/validation, enforce BOLA."""
    db_url = _require_platform_db_or_skip()
    dispose_all_engines()
    rollback_migrations("base", database_url=db_url)
    run_migrations("head", database_url=db_url)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "phase7-e2e-secret-key-at-least-32-bytes")
    reload_settings()

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _reg_verify_login(email: str, name: str, pw: str):
        c = TestClient(app)
        csrf = c.get("/api/auth/csrf").json()["csrf_token"]
        c.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": email, "display_name": name, "password": pw},
        )
        tok = re.search(r"token=([A-Za-z0-9_\-]+)", capsys.readouterr().out).group(1)
        c.post("/api/auth/verify-email", headers={"X-CSRF-Token": csrf}, json={"token": tok})
        l = c.post("/api/auth/login", headers={"X-CSRF-Token": csrf}, json={"email": email, "password": pw})
        return c, l.json()["csrf_token"]

    try:
        alice_c, alice_csrf = _reg_verify_login("alice@example.com", "Alice", "Alice-Pass-123!")
        bob_c, _ = _reg_verify_login("bob@example.com", "Bob", "Bob-Pass-123!")

        with SessionLocal() as db:
            alice_row = db.execute(select(User).where(User.email == "alice@example.com")).scalar_one()
            bob_row = db.execute(select(User).where(User.email == "bob@example.com")).scalar_one()
            alice_mig = MigrationHistory(
                user_id=alice_row.id,
                run_type="MIGRATE_AND_VALIDATE",
                mode="MODE1",
                source_db_type="sqlite",
                target_db_type="postgres",
                source_db_name="src",
                target_db_name="tgt",
                status="SUCCESS",
                total_tables=2,
                correct_tables=2,
                rows_processed=50,
                table_results=[{"table_name": "users_tbl", "status": "Correct", "source_rows": 50, "target_rows": 50}],
            )
            bob_mig = MigrationHistory(
                user_id=bob_row.id,
                run_type="MIGRATE_AND_VALIDATE",
                mode="MODE1",
                source_db_type="mysql",
                target_db_type="postgres",
                source_db_name="bob_src",
                target_db_name="bob_tgt",
                status="FAILED",
                total_tables=1,
                failed_tables=1,
            )
            db.add_all([alice_mig, bob_mig])
            db.commit()
            alice_mig_id = alice_mig.id
            bob_mig_id = bob_mig.id

        dash = alice_c.get("/api/user/dashboard")
        assert dash.status_code == 200
        assert dash.json()["summary"]["total_migrations"] == 1
        assert dash.json()["summary"]["successful_migrations"] == 1

        # Cross-user check in live PostgreSQL
        assert alice_c.get(f"/api/user/migrations/{bob_mig_id}").status_code == 403
        assert bob_c.get(f"/api/user/migrations/{alice_mig_id}/validation").status_code == 403
        assert alice_c.get(f"/api/user/migrations/{alice_mig_id}/validation").json()["validation"]["overall_status"] == "PASSED"

        # CSRF enforced on PATCH /api/user/profile with live cookie
        assert alice_c.patch("/api/user/profile", json={"display_name": "NoCSRF"}).status_code == 403
        assert (
            alice_c.patch(
                "/api/user/profile",
                headers={"X-CSRF-Token": alice_csrf},
                json={"display_name": "Alice PG Updated"},
            ).status_code
            == 200
        )
    finally:
        dispose_all_engines()
        rollback_migrations("base", database_url=db_url)
        engine.dispose()
