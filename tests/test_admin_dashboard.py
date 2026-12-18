"""Tests for Phase 6 Admin Dashboard APIs, UI, statistics, filtering, RBAC, and privacy."""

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
from platform_db.config import normalize_database_url, reload_settings
from platform_db.database import dispose_all_engines, rollback_migrations, run_migrations
from platform_db.models import ActivityLog, User, UserSession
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


class _DashDB:
    """In-memory DB double supporting Phase 6 admin user queries and detail lookups."""

    def __init__(self, users: list[User], activities: list[ActivityLog]) -> None:
        self.users: dict[uuid.UUID, User] = {u.id: u for u in users}
        self.activities: dict[uuid.UUID, ActivityLog] = {a.id: a for a in activities}

    def get(self, model, pk):
        if model is User:
            return self.users.get(pk)
        if model is ActivityLog:
            return self.activities.get(pk)
        return None

    def add(self, obj) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, User):
            self.users[obj.id] = obj
        elif isinstance(obj, ActivityLog):
            self.activities[obj.id] = obj

    def commit(self) -> None:
        return None

    def refresh(self, _obj) -> None:
        return None

    def close(self) -> None:
        return None

    def execute(self, stmt):
        sql_text = str(stmt)

        class _Res:
            def __init__(self, rows=None, scalar_val=None):
                self._rows = list(rows or [])
                self._scalar = scalar_val

            def scalars(self):
                return self

            def all(self):
                return list(self._rows)

            def scalar(self):
                return self._scalar

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

        if "GROUP BY activity_logs.user_id" in sql_text:
            counts: dict[uuid.UUID, int] = {}
            for a in self.activities.values():
                if a.user_id and a.event_type == "MIGRATION_COMPLETED":
                    counts[a.user_id] = counts.get(a.user_id, 0) + 1
            return _Res(rows=list(counts.items()))

        if "count(*)" in sql_text.lower() and "FROM activity_logs" in sql_text:
            uid = stmt.compile().params.get("user_id_1")
            return _Res(
                scalar_val=sum(
                    1
                    for a in self.activities.values()
                    if a.event_type == "MIGRATION_COMPLETED" and (uid is None or a.user_id == uid)
                )
            )

        if "FROM users" in sql_text:
            rows = sorted(
                (u for u in self.users.values() if u.deleted_at is None),
                key=lambda u: u.created_at,
                reverse=True,
            )
            return _Res(rows=rows)

        return _Res(rows=[])


def _make_user(email: str, name: str, role: str = ROLE_USER, *, is_active: bool = True, verified: bool = True) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid.uuid4(),
        email=email.lower(),
        display_name=name,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$secret$secret",
        role=role,
        email_verified_at=now if verified else None,
        is_active=is_active,
        last_login_at=now if verified else None,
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
def _cleanup_phase6(monkeypatch):
    reset_rate_limiter()
    yield
    app.dependency_overrides.clear()
    reset_rate_limiter()
    dispose_all_engines()
    for var in ("DATABASE_URL", "APP_ENV", "AUTH_REQUIRED", "OWNER_EMAIL", "EMAIL_PROVIDER", "SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    reload_settings()


def test_admin_dashboard_access_stats_filters_owner_controls_and_privacy(monkeypatch):
    """Cover all backend Phase 6 requirements: ADMIN/OWNER/USER RBAC, stats, filters, pagination, privacy."""
    owner = _make_user("owner@example.com", "Site Owner", ROLE_OWNER)
    admin = _make_user("admin@example.com", "Alice Admin", ROLE_ADMIN)
    user_bob = _make_user("bob@example.com", "Bob Builder", ROLE_USER, is_active=True, verified=True)
    user_carol = _make_user("carol@example.com", "Carol Disabled", ROLE_USER, is_active=False, verified=False)

    now = datetime.now(timezone.utc)
    m_ok = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_bob.id,
        event_type="MIGRATION_COMPLETED",
        action_description="Completed migration",
        source_db_type="mysql",
        target_db_type="postgres",
        status="SUCCESS",
        duration_ms=1450,
        tables_processed=8,
        rows_processed=1200,
        validation_summary={"total_tables": 8, "correct_tables": 8, "success_pct": 100.0},
        details={"mode": "mode1"},
        ip_hash="hashed_ip_bob",
        created_at=now - timedelta(minutes=30),
    )
    m_part = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_bob.id,
        event_type="MIGRATION_COMPLETED",
        action_description="Completed migration",
        source_db_type="sqlite",
        target_db_type="postgres",
        status="PARTIAL",
        duration_ms=900,
        tables_processed=4,
        rows_processed=500,
        validation_summary={"total_tables": 4, "correct_tables": 3, "partial_tables": 1, "success_pct": 75.0},
        error_summary="orders: row count differs",
        details={"mode": "mode1"},
        created_at=now - timedelta(minutes=20),
    )
    m_fail = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_carol.id,
        event_type="MIGRATION_COMPLETED",
        action_description="Migration failed",
        source_db_type="mssql",
        target_db_type="postgres",
        status="FAILED",
        duration_ms=250,
        tables_processed=1,
        rows_processed=0,
        error_summary="connection failed",
        details={"mode": "mode1"},
        created_at=now - timedelta(minutes=10),
    )
    val_ev = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_bob.id,
        event_type="VALIDATION_COMPLETED",
        action_description="Read-only validation",
        source_db_type="mysql",
        target_db_type="postgres",
        status="PASSED",
        duration_ms=300,
        tables_processed=8,
        rows_processed=1200,
        validation_summary={"total_tables": 8, "correct_tables": 8, "success_pct": 100.0},
        details={"mode": "mode1"},
        created_at=now - timedelta(minutes=5),
    )
    login_ev = ActivityLog(
        id=uuid.uuid4(),
        user_id=user_bob.id,
        event_type="AUTH_LOGIN",
        action_description="User login attempt",
        status="SUCCESS",
        duration_ms=0,
        details={},
        created_at=now,
    )

    users = [owner, admin, user_bob, user_carol]
    acts = [m_ok, m_part, m_fail, val_ev, login_ev]
    fake_db = _DashDB(users, acts)

    # Wire real filtering/overview behavior on audit.router helpers against fake_db
    from audit import router as audit_router_mod

    users_by_id = {u.id: u for u in users}

    def _overview(_db, recent_limit=10):
        migs = [a for a in acts if a.event_type == "MIGRATION_COMPLETED"]
        vals = [a for a in acts if a.event_type == "VALIDATION_COMPLETED"]
        ordered = sorted(acts, key=lambda a: a.created_at, reverse=True)[:recent_limit]
        return {
            "total_users": sum(1 for u in users if u.deleted_at is None),
            "active_users": sum(1 for u in users if u.deleted_at is None and u.is_active),
            "total_migrations": len(migs),
            "successful_migrations": sum(1 for m in migs if m.status == "SUCCESS"),
            "partial_migrations": sum(1 for m in migs if m.status == "PARTIAL"),
            "failed_migrations": sum(1 for m in migs if m.status == "FAILED"),
            "total_validations": len(vals),
            "recent_activities": [
                activity_to_dict(
                    a,
                    user_email=users_by_id[a.user_id].email if a.user_id in users_by_id else None,
                    user_display_name=users_by_id[a.user_id].display_name if a.user_id in users_by_id else None,
                )
                for a in ordered
            ],
        }

    def _query_acts(
        _db,
        *,
        user_id=None,
        event_type=None,
        event_types=None,
        status=None,
        source_db_type=None,
        target_db_type=None,
        search=None,
        date_from=None,
        date_to=None,
        page=1,
        page_size=20,
    ):
        rows = list(acts)
        if user_id is not None:
            rows = [r for r in rows if r.user_id == user_id]
        if event_type:
            rows = [r for r in rows if r.event_type == event_type.strip().upper()]
        elif event_types:
            rows = [r for r in rows if r.event_type in event_types]
        if status:
            rows = [r for r in rows if r.status == status.strip().upper()]
        if source_db_type:
            rows = [r for r in rows if r.source_db_type == source_db_type.strip().lower()]
        if target_db_type:
            rows = [r for r in rows if r.target_db_type == target_db_type.strip().lower()]
        if date_from:
            rows = [r for r in rows if r.created_at >= date_from]
        if date_to:
            rows = [r for r in rows if r.created_at <= date_to]
        if search and search.strip():
            q = search.strip().lower()
            rows = [
                r
                for r in rows
                if q in (r.action_description or "").lower()
                or q in (r.source_db_type or "").lower()
                or q in (r.target_db_type or "").lower()
                or (r.user_id in users_by_id and q in users_by_id[r.user_id].email)
            ]
        rows.sort(key=lambda r: r.created_at, reverse=True)
        total = len(rows)
        start = (page - 1) * page_size
        sliced = rows[start : start + page_size]
        return {
            "items": [
                activity_to_dict(
                    r,
                    user_email=users_by_id[r.user_id].email if r.user_id in users_by_id else None,
                    user_display_name=users_by_id[r.user_id].display_name if r.user_id in users_by_id else None,
                )
                for r in sliced
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        }

    monkeypatch.setattr(audit_router_mod, "query_admin_overview", _overview)
    monkeypatch.setattr(audit_router_mod, "query_activity_logs", _query_acts)

    active_actor = {"user": user_bob}
    app.dependency_overrides[require_authenticated_user] = lambda: (_make_session(active_actor["user"]), active_actor["user"])
    app.dependency_overrides[get_rbac_db] = lambda: fake_db
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    reload_settings()

    client = TestClient(app)

    # 1. USER blocked (403) from ALL admin & owner endpoints + /admin page
    for ep in (
        "/api/admin/overview",
        "/api/admin/users",
        "/api/admin/migrations",
        f"/api/admin/migrations/{m_ok.id}",
        "/api/admin/activity",
        "/api/owner/admins",
    ):
        assert client.get(ep).status_code == 403
    assert client.post(f"/api/owner/admins/{user_bob.id}").status_code == 403

    # 2. ADMIN accesses overview, users, migrations, and activity, but NOT owner-only routes
    active_actor["user"] = admin
    ov = client.get("/api/admin/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["total_users"] == 4
    assert ov_data["active_users"] == 3
    assert ov_data["total_migrations"] == 3
    assert ov_data["successful_migrations"] == 1
    assert ov_data["partial_migrations"] == 1
    assert ov_data["failed_migrations"] == 1
    assert ov_data["total_validations"] == 1
    assert len(ov_data["recent_activities"]) == 5

    # User search, role/status filtering, and migration_count
    u_search = client.get("/api/admin/users?search=bob")
    assert u_search.status_code == 200
    assert len(u_search.json()["users"]) == 1
    assert u_search.json()["users"][0]["migration_count"] == 2

    assert len(client.get("/api/admin/users?role=USER&status=inactive").json()["users"]) == 1
    assert client.get("/api/admin/users?role=SUPERUSER").status_code == 400
    assert client.get("/api/admin/users?status=bad").status_code == 400

    # Individual user detail + user activity
    u_detail = client.get(f"/api/admin/users/{user_bob.id}")
    assert u_detail.status_code == 200
    assert u_detail.json()["user"]["migration_count"] == 2
    assert client.get(f"/api/admin/activity?user_id={user_bob.id}").json()["total"] == 4

    # Migration monitoring & detail inspection
    m_list = client.get("/api/admin/migrations?status=PARTIAL&source_db_type=sqlite").json()
    assert m_list["total"] == 1
    assert m_list["items"][0]["validation_summary"]["partial_tables"] == 1
    m_det = client.get(f"/api/admin/migrations/{m_ok.id}").json()
    assert m_det["migration"]["rows_processed"] == 1200

    # Activity pagination & search filtering
    p1 = client.get("/api/admin/activity?page=1&page_size=2").json()
    assert p1["total"] == 5 and p1["total_pages"] == 3 and len(p1["items"]) == 2
    assert client.get("/api/admin/activity?search=carol").json()["total"] == 1

    # Sensitive fields NEVER exposed
    for forbidden in ("password_hash", "token_hash", "hashed_ip_bob", "$argon2id"):
        assert forbidden not in ov.text
        assert forbidden not in u_search.text
        assert forbidden not in str(m_det)

    # ADMIN CANNOT access owner-only endpoints
    assert client.get("/api/owner/admins").status_code == 403
    assert client.post(f"/api/owner/admins/{user_bob.id}").status_code == 403
    assert client.delete(f"/api/owner/admins/{admin.id}").status_code == 403

    # 3. OWNER accesses dashboard AND appoints / removes ADMIN
    active_actor["user"] = owner
    assert client.get("/api/admin/overview").status_code == 200
    assert client.get("/api/owner/admins").status_code == 200
    assert client.post(f"/api/owner/admins/{user_bob.id}").status_code == 200
    assert user_bob.role == ROLE_ADMIN
    assert client.delete(f"/api/owner/admins/{user_bob.id}").status_code == 200
    assert user_bob.role == ROLE_USER


def test_admin_dashboard_ui_structure_responsiveness_and_owner_gate(monkeypatch):
    """Verify Admin Dashboard HTML/CSS/JS views, sidebar navigation, responsive breakpoints, and /admin guards."""
    client = TestClient(app)
    html = client.get("/").text
    css = client.get("/static/style.css").text
    js = client.get("/static/app.js").text

    # UI elements present
    for marker in (
        'id="btn-nav-admin"',
        'id="admin-view"',
        'id="admin-nav-overview"',
        'id="admin-nav-users"',
        'id="admin-nav-migrations"',
        'id="admin-nav-activity"',
        'id="admin-nav-admins"',
        'id="admin-panel-overview"',
        'id="admin-panel-users"',
        'id="admin-panel-migrations"',
        'id="admin-panel-activity"',
        'id="admin-panel-admins"',
        'id="admin-loading"',
        'id="admin-alert"',
        'id="admin-detail-modal"',
    ):
        assert marker in html

    # Responsive breakpoint for admin shell
    assert "@media (max-width: 960px)" in css
    assert ".admin-shell" in css

    # Owner-only nav visibility guard in JS
    assert "isCurrentUserOwner()" in js
    assert 'els.adminNavAdmins.classList.toggle("hidden", !isCurrentUserOwner())' in js

    # Backend /admin page route enforces USER=403, ADMIN/OWNER=200
    from web import main as web_main_mod

    u_reg = _make_user("u@example.com", "U", ROLE_USER)
    u_adm = _make_user("a@example.com", "A", ROLE_ADMIN)
    u_own = _make_user("o@example.com", "O", ROLE_OWNER)

    monkeypatch.setattr(web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (_make_session(u_reg), u_reg))
    assert client.get("/admin").status_code == 403

    monkeypatch.setattr(web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (_make_session(u_adm), u_adm))
    assert client.get("/admin").status_code == 200

    monkeypatch.setattr(web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (_make_session(u_own), u_own))
    assert client.get("/admin").status_code == 200


def test_admin_dashboard_live_postgres_end_to_end(monkeypatch, capsys):
    """Live platform_db E2E: real SQL aggregates, user search/mig counts, migration monitoring, owner actions."""
    db_url = _require_platform_db_or_skip()
    dispose_all_engines()
    rollback_migrations("base", database_url=db_url)
    run_migrations("head", database_url=db_url)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "phase6-e2e-secret-key-at-least-32-bytes")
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
        owner_c, owner_csrf = _reg_verify_login("owner@example.com", "Owner", "Owner-Pass-123!")
        alice_c, _ = _reg_verify_login("alice@example.com", "Alice", "Alice-Pass-123!")

        with SessionLocal() as db:
            alice = db.execute(select(User).where(User.email == "alice@example.com")).scalar_one()
            db.add(
                ActivityLog(
                    user_id=alice.id,
                    event_type="MIGRATION_COMPLETED",
                    action_description="Completed migration",
                    source_db_type="sqlite",
                    target_db_type="postgres",
                    status="SUCCESS",
                    duration_ms=500,
                    tables_processed=4,
                    rows_processed=100,
                    validation_summary={"total_tables": 4, "correct_tables": 4, "success_pct": 100.0},
                )
            )
            db.commit()
            alice_id = alice.id

        ov = owner_c.get("/api/admin/overview").json()
        assert ov["total_users"] == 2
        assert ov["total_migrations"] == 1
        assert ov["successful_migrations"] == 1

        users_res = owner_c.get("/api/admin/users?search=alice").json()
        assert len(users_res["users"]) == 1
        assert users_res["users"][0]["migration_count"] == 1

        migs_res = owner_c.get("/api/admin/migrations?source_db_type=sqlite").json()
        assert migs_res["total"] == 1
        assert migs_res["items"][0]["user_email"] == "alice@example.com"

        assert alice_c.get("/api/admin/overview").status_code == 403
        assert owner_c.post(f"/api/owner/admins/{alice_id}", headers={"X-CSRF-Token": owner_csrf}).status_code == 200
        assert alice_c.get("/api/admin/overview").status_code == 200
        assert alice_c.get("/api/owner/admins").status_code == 403
    finally:
        dispose_all_engines()
        rollback_migrations("base", database_url=db_url)
        engine.dispose()
