"""Tests for Phase 4 Role-Based Access Control (USER / ADMIN / OWNER) and data isolation."""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from auth.rate_limit import reset_rate_limiter
from auth.rbac import (
    ROLE_ADMIN,
    ROLE_OWNER,
    ROLE_USER,
    assert_owns_resource,
    get_rbac_db,
    require_authenticated_user,
    set_user_active_status,
    set_user_role,
    sync_owner_role,
)
from auth.router import _get_auth_db
from auth.service import register_user
from platform_db.config import PlatformSettings, normalize_database_url, reload_settings
from platform_db.database import dispose_all_engines, rollback_migrations, run_migrations
from platform_db.models import MigrationHistory, User, UserSession
from web.main import app
from web.tenant_state import TENANT_MANAGER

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


class _FakeExecuteResult:
    def __init__(self, rows=None, rowcount: int = 0) -> None:
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar(self):
        return self._rows[0] if self._rows else 0

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _InMemoryPlatformDB:
    """Minimal synchronous DB stand-in for offline RBAC unit/FastAPI verification."""

    def __init__(self, users: list[User] | None = None, migrations: list[MigrationHistory] | None = None) -> None:
        self.users: dict[uuid.UUID, User] = {u.id: u for u in (users or [])}
        self.migrations: dict[uuid.UUID, MigrationHistory] = {m.id: m for m in (migrations or [])}
        self.added: list[object] = []
        self.committed = False

    def get(self, model, pk):
        if model is User:
            return self.users.get(pk)
        if model is MigrationHistory:
            return self.migrations.get(pk)
        return None

    def add(self, obj) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self.added.append(obj)
        if isinstance(obj, User):
            self.users[obj.id] = obj
        elif isinstance(obj, MigrationHistory):
            self.migrations[obj.id] = obj

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        self.committed = True

    def refresh(self, _obj) -> None:
        return None

    def close(self) -> None:
        return None

    def execute(self, stmt):
        sql_text = str(stmt)
        params = stmt.compile().params

        # Handle sync_owner_role UPDATE users SET role=... WHERE role = ... AND email != ...
        if sql_text.startswith("UPDATE users"):
            if "revoked_at" in sql_text:
                return _FakeExecuteResult(rowcount=0)
            target_email = params.get("email_1")
            new_role = params.get("role")
            old_role = params.get("role_1")
            changed = 0
            for u in self.users.values():
                if u.role == old_role and u.email != target_email:
                    u.role = new_role
                    changed += 1
            return _FakeExecuteResult(rowcount=changed)

        if sql_text.startswith("UPDATE sessions"):
            return _FakeExecuteResult(rowcount=0)

        if "FROM migration_history" in sql_text:
            uid = params.get("user_id_1")
            rows = [m for m in self.migrations.values() if m.user_id == uid]
            return _FakeExecuteResult(rows=rows)

        if "FROM users" in sql_text:
            if "email_1" in params:
                email = params["email_1"]
                rows = [u for u in self.users.values() if u.email == email]
                return _FakeExecuteResult(rows=rows)
            if "role_1" in params:
                allowed = set(params["role_1"])
                rows = [u for u in self.users.values() if u.role in allowed and u.deleted_at is None]
                return _FakeExecuteResult(rows=rows)
            return _FakeExecuteResult(rows=list(self.users.values()))

        return _FakeExecuteResult(rows=[])


def _make_user(
    *,
    email: str,
    display_name: str,
    role: str = ROLE_USER,
    verified: bool = True,
    is_active: bool = True,
) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid.uuid4(),
        email=email.strip().lower(),
        display_name=display_name,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$fakehash$fakehash",
        role=role,
        email_verified_at=now if verified else None,
        is_active=is_active,
        created_at=now,
        updated_at=now,
    )


def _make_session(user: User) -> UserSession:
    now = datetime.now(timezone.utc)
    return UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash="sess_hash_" + str(user.id),
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )


@pytest.fixture(autouse=True)
def _cleanup_rbac_env_and_overrides(monkeypatch):
    reset_rate_limiter()
    yield
    app.dependency_overrides.clear()
    reset_rate_limiter()
    dispose_all_engines()
    for var in ("DATABASE_URL", "APP_ENV", "AUTH_REQUIRED", "OWNER_EMAIL", "EMAIL_PROVIDER", "SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    reload_settings()


# ---------------------------------------------------------------------------
# Offline Tests Covering All 10 RBAC Requirements
# ---------------------------------------------------------------------------


def test_rbac_user_admin_owner_permissions_and_escalation_blocks(monkeypatch):
    """Cover requirements 1-7: USER, ADMIN, OWNER route access, hierarchy & self-role blocks."""
    owner = _make_user(email="owner@example.com", display_name="Site Owner", role=ROLE_OWNER)
    admin = _make_user(email="admin@example.com", display_name="Alice Admin", role=ROLE_ADMIN)
    user1 = _make_user(email="user1@example.com", display_name="Bob User", role=ROLE_USER)
    user2 = _make_user(email="user2@example.com", display_name="Carol User", role=ROLE_USER)

    mig1 = MigrationHistory(
        id=uuid.uuid4(),
        user_id=user1.id,
        run_type="MIGRATE_AND_VALIDATE",
        mode="MODE1",
        source_db_type="sqlite",
        target_db_type="sqlite",
        source_db_name="u1_src",
        target_db_name="u1_tgt",
        status="SUCCESS",
        total_tables=3,
        correct_tables=3,
        started_at=datetime.now(timezone.utc),
        table_results=[],
    )
    mig2 = MigrationHistory(
        id=uuid.uuid4(),
        user_id=user2.id,
        run_type="VALIDATE_ONLY",
        mode="MODE1",
        source_db_type="postgres",
        target_db_type="postgres",
        source_db_name="u2_src",
        target_db_name="u2_tgt",
        status="SUCCESS",
        total_tables=1,
        correct_tables=1,
        started_at=datetime.now(timezone.utc),
        table_results=[],
    )
    fake_db = _InMemoryPlatformDB(users=[owner, admin, user1, user2], migrations=[mig1, mig2])

    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    reload_settings()

    active_actor = {"user": user1}

    def _override_auth():
        u = active_actor["user"]
        return _make_session(u), u

    def _override_db():
        yield fake_db

    app.dependency_overrides[require_authenticated_user] = _override_auth
    app.dependency_overrides[get_rbac_db] = _override_db
    client = TestClient(app)

    # --- Requirement 1 & 5: USER access restrictions & cannot access admin/owner routes ---
    assert client.get("/api/user/migrations").status_code == 200
    assert [m["id"] for m in client.get("/api/user/migrations").json()["migrations"]] == [str(mig1.id)]
    assert client.get(f"/api/user/migrations/{mig1.id}").status_code == 200
    assert client.get("/api/admin/users").status_code == 403
    assert client.get(f"/api/admin/users/{user2.id}").status_code == 403
    assert client.patch(f"/api/admin/users/{user2.id}/status", json={"is_active": False}).status_code == 403
    assert client.get("/api/owner/admins").status_code == 403
    assert client.post(f"/api/owner/admins/{user2.id}").status_code == 403
    assert client.patch(f"/api/owner/users/{user2.id}/role", json={"role": "ADMIN"}).status_code == 403
    assert client.delete(f"/api/owner/admins/{admin.id}").status_code == 403

    # Requirement 10: Cross-user resource isolation (USER1 cannot view USER2 migration)
    assert client.get(f"/api/user/migrations/{mig2.id}").status_code == 403
    # Client-supplied user_id query param is ignored server-side
    assert [m["user_id"] for m in client.get(f"/api/user/migrations?user_id={user2.id}").json()["migrations"]] == [
        str(user1.id)
    ]

    # --- Requirement 2, 4 & 6: ADMIN permissions vs OWNER-only restrictions ---
    active_actor["user"] = admin
    assert client.get("/api/admin/users").status_code == 200
    assert client.get(f"/api/admin/users/{user1.id}").status_code == 200
    # ADMIN can disable/enable a regular USER
    disable_u1 = client.patch(f"/api/admin/users/{user1.id}/status", json={"is_active": False})
    assert disable_u1.status_code == 200
    assert user1.is_active is False
    # Re-enable user1
    assert client.patch(f"/api/admin/users/{user1.id}/status", json={"is_active": True}).status_code == 200

    # ADMIN CANNOT modify OWNER status or another ADMIN, nor self
    assert client.patch(f"/api/admin/users/{owner.id}/status", json={"is_active": False}).status_code == 403
    assert client.patch(f"/api/admin/users/{admin.id}/status", json={"is_active": False}).status_code == 403

    # ADMIN CANNOT access owner-only routes or appoint/remove admins or promote self to OWNER
    assert client.get("/api/owner/admins").status_code == 403
    assert client.post(f"/api/owner/admins/{user2.id}").status_code == 403
    assert client.patch(f"/api/owner/users/{user2.id}/role", json={"role": "ADMIN"}).status_code == 403
    assert client.patch(f"/api/owner/users/{admin.id}/role", json={"role": "OWNER"}).status_code == 403
    assert client.delete(f"/api/owner/admins/{admin.id}").status_code == 403

    # Even OWNER role without matching OWNER_EMAIL is denied owner privileges
    spoof_owner = _make_user(email="imposter@example.com", display_name="Spoof", role=ROLE_OWNER)
    active_actor["user"] = spoof_owner
    assert client.get("/api/owner/admins").status_code == 403

    # --- Requirement 3 & 7: OWNER permissions & role-modification safeguards ---
    active_actor["user"] = owner
    admins_list = client.get("/api/owner/admins")
    assert admins_list.status_code == 200
    assert {a["email"] for a in admins_list.json()["admins"]} == {"owner@example.com", "admin@example.com"}

    # OWNER appoints user2 as ADMIN
    appoint_res = client.post(f"/api/owner/admins/{user2.id}")
    assert appoint_res.status_code == 200
    assert user2.role == ROLE_ADMIN

    # OWNER removes ADMIN privileges from admin -> reverts to USER
    revoke_res = client.delete(f"/api/owner/admins/{admin.id}")
    assert revoke_res.status_code == 200
    assert admin.role == ROLE_USER

    # OWNER cannot self-modify role or assign OWNER via API
    assert client.patch(f"/api/owner/users/{owner.id}/role", json={"role": "USER"}).status_code == 403
    assert client.patch(f"/api/owner/users/{user2.id}/role", json={"role": "OWNER"}).status_code == 403
    assert client.post(f"/api/owner/admins/{owner.id}").status_code == 403

    # OWNER can manage ADMIN status
    assert client.patch(f"/api/admin/users/{user2.id}/status", json={"is_active": False}).status_code == 200
    assert user2.is_active is False


def test_public_registration_always_assigns_user_and_blocks_self_role_change(monkeypatch, capsys):
    """Cover requirements 7 & 8: public register ignores/rejects elevated roles & profile blocks role tampering."""
    fake_db = _InMemoryPlatformDB()
    settings = PlatformSettings(_env_file=None, APP_ENV="local", EMAIL_PROVIDER="console", OWNER_EMAIL="owner@example.com")

    # Register normal user via service (even if caller is OWNER_EMAIL, initial registration is USER until verified)
    res = register_user(
        fake_db,
        email="owner@example.com",
        display_name="Owner Candidate",
        password="Strong-Owner-Password-99!",
        ip_address="127.0.0.1",
        settings=settings,
    )
    assert res["ok"] is True
    capsys.readouterr()
    created = next(u for u in fake_db.users.values() if u.email == "owner@example.com")
    assert created.role == ROLE_USER
    assert created.email_verified_at is None

    # Register via HTTP endpoint attempting to inject role="OWNER" or role="ADMIN"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    reload_settings()

    def _override_auth_db():
        yield fake_db

    app.dependency_overrides[_get_auth_db] = _override_auth_db
    client = TestClient(app)
    csrf = client.get("/api/auth/csrf").json()["csrf_token"]
    http_reg = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={
            "email": "attacker@example.com",
            "display_name": "Attacker",
            "password": "Attacker-Password-99!",
            "role": "OWNER",
        },
    )
    assert http_reg.status_code == 200
    capsys.readouterr()
    attacker = next(u for u in fake_db.users.values() if u.email == "attacker@example.com")
    assert attacker.role == ROLE_USER

    # Attempting to modify own role via PATCH /api/profile is rejected with 403
    attacker.email_verified_at = datetime.now(timezone.utc)
    from auth import router as auth_router_mod

    monkeypatch.setattr(
        auth_router_mod,
        "resolve_session_and_user",
        lambda *_a, **_kw: (_make_session(attacker), attacker),
    )
    monkeypatch.setattr(auth_router_mod, "validate_csrf_for_request", lambda *_a, **_kw: None)
    tamper_res = client.patch(
        "/api/profile",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "Attacker", "role": "ADMIN"},
    )
    assert tamper_res.status_code == 403
    assert attacker.role == ROLE_USER


def test_owner_initialization_and_exclusive_sync_via_owner_email():
    """Cover requirement 9: OWNER_EMAIL promotes verified matching user and demotes stale OWNER."""
    stale_owner = _make_user(email="oldowner@example.com", display_name="Old Owner", role=ROLE_OWNER)
    new_owner_unverified = _make_user(
        email="newowner@example.com", display_name="New Owner", role=ROLE_USER, verified=False
    )
    regular = _make_user(email="user@example.com", display_name="Regular", role=ROLE_USER)
    fake_db = _InMemoryPlatformDB(users=[stale_owner, new_owner_unverified, regular])

    settings = PlatformSettings(_env_file=None, OWNER_EMAIL="NewOwner@Example.COM")

    # Unverified OWNER_EMAIL is NOT promoted; stale OWNER is demoted
    sync1 = sync_owner_role(fake_db, settings)
    assert sync1["demoted_count"] == 1
    assert sync1["promoted"] is False
    assert stale_owner.role == ROLE_USER
    assert new_owner_unverified.role == ROLE_USER

    # Once verified, sync_owner_role grants OWNER exclusively
    new_owner_unverified.email_verified_at = datetime.now(timezone.utc)
    sync2 = sync_owner_role(fake_db, settings)
    assert sync2["promoted"] is True
    assert new_owner_unverified.role == ROLE_OWNER
    assert stale_owner.role == ROLE_USER
    assert regular.role == ROLE_USER


def test_cross_user_migration_job_isolation_and_unauthenticated_page_guards(monkeypatch):
    """Cover requirement 10 & 4: cross-user background job polling isolation + /admin route guards."""
    user_a = _make_user(email="a@example.com", display_name="User A", role=ROLE_USER)
    user_b = _make_user(email="b@example.com", display_name="User B", role=ROLE_USER)
    job_id = str(uuid.uuid4())
    TENANT_MANAGER.register_job(
        {
            "job_id": job_id,
            "owner_user_id": str(user_a.id),
            "status": "completed",
            "is_demo": False,
        }
    )

    try:
        from web import main as web_main_mod

        # Unauthenticated -> /admin redirects to /login; /api/migrate/{job_id} returns 401
        monkeypatch.setattr(web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (None, None))
        client = TestClient(app)
        admin_page = client.get("/admin", follow_redirects=False)
        assert admin_page.status_code == 302
        assert admin_page.headers["location"] == "/login"
        assert client.get(f"/api/migrate/{job_id}").status_code == 401

        # Authenticated User B -> 403 on User A's job AND 403 on /admin
        monkeypatch.setattr(
            web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (_make_session(user_b), user_b)
        )
        assert client.get(f"/api/migrate/{job_id}").status_code == 403
        assert client.get("/admin").status_code == 403

        # Authenticated User A -> 200 on own job (without leaking owner_user_id)
        monkeypatch.setattr(
            web_main_mod, "resolve_session_and_user", lambda *_a, **_kw: (_make_session(user_a), user_a)
        )
        own_job = client.get(f"/api/migrate/{job_id}")
        assert own_job.status_code == 200
        assert "owner_user_id" not in own_job.json()

        # assert_owns_resource raises 403 directly for mismatched user
        with pytest.raises(HTTPException) as exc_info:
            assert_owns_resource(user_b, user_a.id)
        assert exc_info.value.status_code == 403
    finally:
        TENANT_MANAGER.delete_job_for_tests(job_id)


# ---------------------------------------------------------------------------
# Full PostgreSQL End-to-End RBAC Test (skipped cleanly when platform_db offline)
# ---------------------------------------------------------------------------


def test_rbac_live_postgres_end_to_end(monkeypatch, capsys):
    """Full PostgreSQL E2E: register -> verify OWNER_EMAIL -> appoint/revoke ADMIN -> enforce isolation."""
    db_url = _require_platform_db_or_skip()
    dispose_all_engines()
    rollback_migrations("base", database_url=db_url)
    run_migrations("head", database_url=db_url)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "phase4-e2e-secret-key-at-least-32-bytes")
    reload_settings()

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _register_verify_login(email: str, name: str, password: str) -> tuple[TestClient, str]:
        c = TestClient(app)
        csrf = c.get("/api/auth/csrf").json()["csrf_token"]
        c.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": email, "display_name": name, "password": password, "role": "ADMIN"},
        )
        tok = re.search(r"token=([A-Za-z0-9_\-]+)", capsys.readouterr().out).group(1)
        assert c.post("/api/auth/verify-email", headers={"X-CSRF-Token": csrf}, json={"token": tok}).status_code == 200
        lres = c.post("/api/auth/login", headers={"X-CSRF-Token": csrf}, json={"email": email, "password": password})
        assert lres.status_code == 200
        return c, lres.json()["csrf_token"]

    try:
        owner_client, owner_csrf = _register_verify_login("owner@example.com", "Owner", "Owner-Pass-123!")
        alice_client, alice_csrf = _register_verify_login("alice@example.com", "Alice", "Alice-Pass-123!")
        bob_client, bob_csrf = _register_verify_login("bob@example.com", "Bob", "Bob-Pass-123!")

        with SessionLocal() as db:
            owner_row = db.execute(select(User).where(User.email == "owner@example.com")).scalar_one()
            alice_row = db.execute(select(User).where(User.email == "alice@example.com")).scalar_one()
            bob_row = db.execute(select(User).where(User.email == "bob@example.com")).scalar_one()
            assert owner_row.role == ROLE_OWNER
            assert alice_row.role == ROLE_USER
            assert bob_row.role == ROLE_USER

            bob_mig = MigrationHistory(
                user_id=bob_row.id,
                run_type="MIGRATE_AND_VALIDATE",
                mode="MODE1",
                source_db_type="sqlite",
                target_db_type="sqlite",
                source_db_name="bob_src",
                target_db_name="bob_tgt",
                status="SUCCESS",
            )
            db.add(bob_mig)
            db.commit()
            bob_mig_id = bob_mig.id
            alice_id = alice_row.id
            bob_id = bob_row.id

        # Cross-user isolation & USER blocked from admin
        assert alice_client.get(f"/api/user/migrations/{bob_mig_id}").status_code == 403
        assert bob_client.get(f"/api/user/migrations/{bob_mig_id}").status_code == 200
        assert alice_client.get("/api/admin/users").status_code == 403

        # OWNER appoints Alice as ADMIN
        assert owner_client.post(f"/api/owner/admins/{alice_id}", headers={"X-CSRF-Token": owner_csrf}).status_code == 200
        assert alice_client.get("/api/admin/users").status_code == 200
        # ADMIN Alice cannot appoint Bob or access owner routes
        assert alice_client.post(f"/api/owner/admins/{bob_id}", headers={"X-CSRF-Token": alice_csrf}).status_code == 403
        assert alice_client.get("/api/owner/admins").status_code == 403

        # OWNER removes Alice ADMIN role
        assert owner_client.delete(f"/api/owner/admins/{alice_id}", headers={"X-CSRF-Token": owner_csrf}).status_code == 200
        assert alice_client.get("/api/admin/users").status_code == 403
    finally:
        dispose_all_engines()
        rollback_migrations("base", database_url=db_url)
        engine.dispose()
