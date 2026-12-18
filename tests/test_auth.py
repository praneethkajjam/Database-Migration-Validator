"""Tests for Phase 3 authentication, email delivery, CSRF, rate limiting, and access rules."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from auth.email_service import (
    BrevoEmailSender,
    ConsoleEmailSender,
    EmailConfigError,
    EmailMessage,
    ResendEmailSender,
    get_email_sender,
)
from auth.rate_limit import RATE_LIMITER, RateLimitError, reset_rate_limiter
from auth.security import (
    generate_csrf_token,
    generate_token,
    hash_ip,
    hash_password,
    hash_token,
    normalize_email,
    validate_display_name,
    validate_password_policy,
    verify_csrf_token,
    verify_password,
)
from platform_db.config import PlatformSettings, normalize_database_url, reload_settings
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


@pytest.fixture(autouse=True)
def _reset_auth_env_and_limits(monkeypatch):
    reset_rate_limiter()
    yield
    reset_rate_limiter()
    dispose_all_engines()
    for var in ("DATABASE_URL", "APP_ENV", "AUTH_REQUIRED", "EMAIL_PROVIDER", "EMAIL_API_KEY", "EMAIL_FROM", "SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    reload_settings()


@pytest.fixture()
def pg_auth_client(monkeypatch):
    """Yield `(client, SessionLocal)` backed by freshly migrated Docker platform_db."""
    db_url = _require_platform_db_or_skip()
    dispose_all_engines()
    rollback_migrations("base", database_url=db_url)
    run_migrations("head", database_url=db_url)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("EMAIL_PROVIDER", "console")
    monkeypatch.setenv("SECRET_KEY", "phase3-test-secret-key-at-least-32-bytes")
    monkeypatch.setenv("APP_BASE_URL", "http://testserver")
    reload_settings()

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    client = TestClient(app)
    try:
        yield client, SessionLocal
    finally:
        dispose_all_engines()
        rollback_migrations("base", database_url=db_url)
        engine.dispose()


def _extract_token_from_output(text_out: str) -> str:
    match = re.search(r"token=([A-Za-z0-9_\-]+)", text_out)
    assert match is not None, f"Could not find token in email output:\n{text_out}"
    return match.group(1)


def _bootstrap_csrf(client: TestClient) -> str:
    res = client.get("/api/auth/csrf")
    assert res.status_code == 200
    return res.json()["csrf_token"]


# ---------------------------------------------------------------------------
# Offline Security, Email Provider, Rate Limit & Gate Unit Tests
# ---------------------------------------------------------------------------


def test_security_primitives_and_password_policy():
    """Verify Argon2id non-truncation, password/email/display-name validation, tokens, and CSRF."""
    # Argon2id does NOT truncate long passwords (up to 128 chars)
    base = "A" * 118
    p1 = base + "1!"
    p2 = base + "2?"
    h1 = hash_password(p1)
    assert h1.startswith("$argon2")
    assert verify_password(h1, p1) is True
    assert verify_password(h1, p2) is False

    # Weak / too-short / too-long / common passwords rejected
    with pytest.raises(ValueError):
        validate_password_policy("short123")
    with pytest.raises(ValueError):
        validate_password_policy("x" * 129)
    with pytest.raises(ValueError):
        validate_password_policy("Password123")
    with pytest.raises(ValueError):
        validate_password_policy("user@example.com", email="user@example.com")
    validate_password_policy("Strong-Pass-With-128-Check!" * 2, email="user@example.com")

    # Email normalization & validation
    assert normalize_email("  Alice@Example.COM ") == "alice@example.com"
    with pytest.raises(ValueError):
        normalize_email("not-an-email")

    # Display name
    assert validate_display_name("  Ada\x00Lovelace  ") == "Ada Lovelace"
    with pytest.raises(ValueError):
        validate_display_name("   ")
    with pytest.raises(ValueError):
        validate_display_name("x" * 61)

    # Tokens & IP hash never match plaintext
    raw = generate_token()
    assert hash_token(raw) != raw
    assert hash_ip("203.0.113.5", "secret") != "203.0.113.5"

    # Session-bound CSRF token verification
    csrf = generate_csrf_token("sess:abc123", "secret")
    assert verify_csrf_token(csrf, "sess:abc123", "secret") is True
    assert verify_csrf_token(csrf, "sess:other", "secret") is False


def test_email_providers_console_guard_and_https_backends(capsys):
    """Console backend allowed only in local; Brevo/Resend send via HTTPS httpx."""
    local_cfg = PlatformSettings(_env_file=None, APP_ENV="local", EMAIL_PROVIDER="console")
    sender = get_email_sender(local_cfg)
    assert isinstance(sender, ConsoleEmailSender)
    sender.send(
        EmailMessage(
            to_email="user@example.com",
            subject="Verify",
            text_body="Link: http://localhost:8000/#verify-email?token=abc",
            html_body="<p>Verify</p>",
            template_name="verify_email",
        )
    )
    out = capsys.readouterr().out
    assert "http://localhost:8000/#verify-email?token=abc" in out

    # Staging/production MUST reject console or unconfigured email provider
    for env in ("staging", "production"):
        with pytest.raises(EmailConfigError):
            get_email_sender(PlatformSettings(_env_file=None, APP_ENV=env, EMAIL_PROVIDER=""))
        with pytest.raises(EmailConfigError):
            get_email_sender(PlatformSettings(_env_file=None, APP_ENV=env, EMAIL_PROVIDER="console"))

    # Resend & Brevo via MockTransport (zero network calls)
    captured_requests: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured_requests.append((str(req.url), dict(req.headers)))
        return httpx.Response(200, json={"id": "msg_1"})

    transport = httpx.MockTransport(handler)
    resend_sender = ResendEmailSender("re_test_key", "noreply@example.com", transport=transport)
    resend_sender.send(
        EmailMessage(
            to_email="u@example.com",
            subject="Hi",
            text_body="hi",
            html_body="<p>hi</p>",
            template_name="verify_email",
        )
    )
    brevo_sender = BrevoEmailSender("br_test_key", "noreply@example.com", transport=transport)
    brevo_sender.send(
        EmailMessage(
            to_email="u@example.com",
            subject="Hi",
            text_body="hi",
            html_body="<p>hi</p>",
            template_name="verify_email",
        )
    )
    assert captured_requests[0][0] == "https://api.resend.com/emails"
    assert captured_requests[0][1]["authorization"] == "Bearer re_test_key"
    assert captured_requests[1][0] == "https://api.brevo.com/v3/smtp/email"
    assert captured_requests[1][1]["api-key"] == "br_test_key"


def test_rate_limiter_and_failed_login_cooldown():
    """Rate limiter raises clear 'try again in N minute(s)' messages and tracks login cooldowns."""
    for _ in range(3):
        RATE_LIMITER.check_and_record("test_bucket", "ip1", limit=3, window_seconds=120)
    with pytest.raises(RateLimitError, match=r"try again in \d+ minute"):
        RATE_LIMITER.check_and_record("test_bucket", "ip1", limit=3, window_seconds=120)

    for _ in range(5):
        RATE_LIMITER.record_failed_login("alice@example.com", threshold=5, cooldown_seconds=120)
    with pytest.raises(RateLimitError, match=r"try again in \d+ minute"):
        RATE_LIMITER.check_login_cooldown("alice@example.com")

    RATE_LIMITER.clear_failed_logins("alice@example.com")
    RATE_LIMITER.check_login_cooldown("alice@example.com")


def test_auth_required_defaults_startup_guard_security_headers_and_mode_gating(monkeypatch):
    """AUTH_REQUIRED defaults, startup guard, security headers, and public Demo vs protected Mode 1/2."""
    # 1. Defaults: local -> False, staging/production -> True
    assert PlatformSettings(_env_file=None, APP_ENV="local").auth_required is False
    assert PlatformSettings(_env_file=None, APP_ENV="staging").auth_required is True
    assert PlatformSettings(_env_file=None, APP_ENV="production").auth_required is True
    assert PlatformSettings(_env_file=None, APP_ENV="staging", AUTH_REQUIRED="false").auth_required is False

    # 2. Startup refuses to start if AUTH_REQUIRED=true and DATABASE_URL is missing
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AUTH_REQUIRED", raising=False)
    reload_settings()
    with pytest.raises(RuntimeError, match="AUTH_REQUIRED is true, but DATABASE_URL is not configured"):
        with TestClient(app):
            pass

    # 3. With AUTH_REQUIRED=true and mocked DB health, Mode 1/2 require auth while Demo/landing/health stay public
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@127.0.0.1:59999/platform_db")
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    reload_settings()

    client = TestClient(app)

    # Landing, /health, static assets, and auth UI markers are public + carry security headers
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert root_res.headers["X-Content-Type-Options"] == "nosniff"
    assert root_res.headers["X-Frame-Options"] == "DENY"
    assert root_res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    csp = root_res.headers["Content-Security-Policy"]
    assert "cdn.jsdelivr.net" in csp

    html = root_res.text
    for marker in (
        'id="btn-nav-login"',
        'id="btn-nav-register"',
        'id="btn-nav-profile"',
        'id="btn-nav-logout"',
        'id="view-login"',
        'id="view-register"',
        'id="view-check-email"',
        'id="view-verify-result"',
        'id="view-forgot-password"',
        'id="view-reset-password"',
        'id="view-profile"',
        "Please log in to use this mode. You can try the demo without an account.",
    ):
        assert marker in html

    assert client.get("/health").status_code == 200
    assert client.get("/api/defaults").status_code == 200

    # Protected Mode 1 / Mode 2 pages redirect to /login when logged out
    for page in ("/mode1", "/mode2", "/profile"):
        r = client.get(page, follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "/login"

    # Protected Mode 1 & Mode 2 API endpoints return 401 when logged out
    assert client.post("/api/mode", json={"mode": "mode1"}).status_code == 401
    assert client.post("/api/mode", json={"mode": "mode2"}).status_code == 401
    assert client.post("/api/test-connection", json={"db_type": "sqlite", "database": "x.db"}).status_code == 401
    assert client.post("/api/migrate", json={}).status_code == 401
    assert client.post("/api/validate", json={}).status_code == 401
    assert client.get("/api/history").status_code == 401
    assert client.get("/api/mode2/demo-databases").status_code == 401

    # Demo (Mode 3) stays PUBLIC even while logged out with AUTH_REQUIRED=true
    assert client.post("/api/mode", json={"mode": "demo"}).status_code == 200
    demo_start = client.post("/api/demo/start", json={"size": "small"})
    assert demo_start.status_code == 200
    demo_job_id = demo_start.json()["job_id"]
    assert client.get(f"/api/migrate/{demo_job_id}").status_code == 200
    assert client.post("/api/demo/reset").status_code == 200


# ---------------------------------------------------------------------------
# Full PostgreSQL End-to-End Auth Flows (skipped cleanly if platform_db offline)
# ---------------------------------------------------------------------------


def test_full_auth_registration_verification_login_csrf_ratelimit_logout_and_reset(pg_auth_client, capsys):
    """Test registration, verification, no user enumeration, login/logout, CSRF, rate limit, and password reset."""
    client, SessionLocal = pg_auth_client
    csrf = _bootstrap_csrf(client)

    # CSRF rejection on auth mutations
    no_csrf = client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "display_name": "Alice", "password": "Valid-Password-99!"},
    )
    assert no_csrf.status_code == 403

    # Invalid email and weak password rejections
    assert (
        client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": "bad-email", "display_name": "Alice", "password": "Valid-Password-99!"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={"email": "alice@example.com", "display_name": "Alice", "password": "short"},
        ).status_code
        == 400
    )

    # Valid registration
    reg_res = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={"email": "  Alice@Example.com ", "display_name": "Alice", "password": "Valid-Password-99!"},
    )
    assert reg_res.status_code == 200
    reg_msg = reg_res.json()["message"]
    verify_output = capsys.readouterr().out
    verify_token = _extract_token_from_output(verify_output)

    # Duplicate email returns IDENTICAL generic response (no enumeration)
    dup_res = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf},
        json={"email": "alice@example.com", "display_name": "Alice2", "password": "Valid-Password-99!"},
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["message"] == reg_msg

    # Passwords & raw tokens are NOT stored plaintext in DB
    with SessionLocal() as db:
        u = db.execute(select(User).where(User.email == "alice@example.com")).scalar_one()
        assert u.role == "USER"
        assert u.password_hash.startswith("$argon2")
        assert "Valid-Password-99!" not in u.password_hash
        tok_row = db.execute(select(AuthToken).where(AuthToken.user_id == u.id)).scalar_one()
        assert tok_row.token_hash != verify_token

    # Login before verification fails cleanly with EMAIL_UNVERIFIED + can_resend
    unverified_login = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf},
        json={"email": "alice@example.com", "password": "Valid-Password-99!"},
    )
    assert unverified_login.status_code == 403
    assert unverified_login.json()["code"] == "EMAIL_UNVERIFIED"
    assert unverified_login.json()["can_resend"] is True

    # Unknown vs wrong password return identical 401 message (no enumeration)
    bad_unknown = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf},
        json={"email": "nobody@example.com", "password": "Valid-Password-99!"},
    )
    bad_wrong = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf},
        json={"email": "alice@example.com", "password": "Wrong-Password-99!"},
    )
    assert bad_unknown.status_code == 401
    assert bad_wrong.status_code == 401
    assert bad_unknown.json()["detail"] == bad_wrong.json()["detail"]

    # Expired token fails cleanly
    with SessionLocal() as db:
        tok_row = db.execute(select(AuthToken).where(AuthToken.token_hash == hash_token(verify_token))).scalar_one()
        tok_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    assert (
        client.post("/api/auth/verify-email", headers={"X-CSRF-Token": csrf}, json={"token": verify_token}).status_code
        == 400
    )

    # Resend verification (same message for unknown & known)
    res_unknown = client.post(
        "/api/auth/resend-verification",
        headers={"X-CSRF-Token": csrf},
        json={"email": "nobody@example.com"},
    )
    res_known = client.post(
        "/api/auth/resend-verification",
        headers={"X-CSRF-Token": csrf},
        json={"email": "alice@example.com"},
    )
    assert res_unknown.status_code == 200
    assert res_known.status_code == 200
    assert res_unknown.json()["message"] == res_known.json()["message"]
    fresh_verify_token = _extract_token_from_output(capsys.readouterr().out)

    # Verify email succeeds once, reused fails
    assert (
        client.post(
            "/api/auth/verify-email", headers={"X-CSRF-Token": csrf}, json={"token": fresh_verify_token}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/auth/verify-email", headers={"X-CSRF-Token": csrf}, json={"token": fresh_verify_token}
        ).status_code
        == 400
    )

    reset_rate_limiter()

    # Login succeeds, sets HttpOnly cookie, rotates CSRF, and allows Mode 1 API with CSRF
    login_res = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf},
        json={"email": "alice@example.com", "password": "Valid-Password-99!"},
    )
    assert login_res.status_code == 200
    session_csrf = login_res.json()["csrf_token"]
    assert session_csrf != csrf
    assert "dbm_session" in client.cookies

    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["authenticated"] is True
    assert me_res.json()["user"]["email"] == "alice@example.com"

    # Authenticated endpoint MUST reject missing CSRF when logged in
    assert client.post("/api/mode", json={"mode": "mode1"}).status_code == 403
    assert client.post("/api/mode", headers={"X-CSRF-Token": session_csrf}, json={"mode": "mode1"}).status_code == 200

    # Forgot password (generic response; 2nd request invalidates 1st token; reset revokes sessions)
    fp1 = client.post(
        "/api/auth/forgot-password",
        headers={"X-CSRF-Token": session_csrf},
        json={"email": "alice@example.com"},
    )
    fp_unknown = client.post(
        "/api/auth/forgot-password",
        headers={"X-CSRF-Token": session_csrf},
        json={"email": "unknown@example.com"},
    )
    assert fp1.status_code == 200
    assert fp1.json()["message"] == fp_unknown.json()["message"]
    reset_tok_1 = _extract_token_from_output(capsys.readouterr().out)

    client.post(
        "/api/auth/forgot-password",
        headers={"X-CSRF-Token": session_csrf},
        json={"email": "alice@example.com"},
    )
    reset_tok_2 = _extract_token_from_output(capsys.readouterr().out)

    # First reset token was invalidated by second request
    assert (
        client.post(
            "/api/auth/reset-password",
            headers={"X-CSRF-Token": session_csrf},
            json={"token": reset_tok_1, "new_password": "New-Valid-Password-99!"},
        ).status_code
        == 400
    )

    reset_done = client.post(
        "/api/auth/reset-password",
        headers={"X-CSRF-Token": session_csrf},
        json={"token": reset_tok_2, "new_password": "New-Valid-Password-99!"},
    )
    assert reset_done.status_code == 200
    assert "password was changed" in capsys.readouterr().out.lower()

    # Old session revoked after password reset
    assert client.get("/api/auth/me").json()["authenticated"] is False

    # Rate limit triggers after repeated failed logins
    csrf2 = _bootstrap_csrf(client)
    got_429 = False
    for _ in range(12):
        r = client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf2},
            json={"email": "alice@example.com", "password": "Bad-Password-99!"},
        )
        if r.status_code == 429:
            got_429 = True
            assert "try again in" in r.json()["detail"].lower()
            break
    assert got_429 is True


def test_profile_edit_email_change_password_change_logout_all_session_expiry_and_delete(pg_auth_client, capsys):
    """Test profile editing, email re-verification, password change, logout-all, session expiry, and soft-delete."""
    client1, SessionLocal = pg_auth_client
    client2 = TestClient(app)

    csrf1 = _bootstrap_csrf(client1)
    client1.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf1},
        json={"email": "bob@example.com", "display_name": "Bob", "password": "Bob-Secret-Pass-11!"},
    )
    vtok = _extract_token_from_output(capsys.readouterr().out)
    client1.post("/api/auth/verify-email", headers={"X-CSRF-Token": csrf1}, json={"token": vtok})

    # Also register another verified user to check duplicate email rejection on change-email
    client1.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": csrf1},
        json={"email": "taken@example.com", "display_name": "Taken", "password": "Taken-Secret-Pass-11!"},
    )
    capsys.readouterr()

    # Log in from two clients
    l1 = client1.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf1},
        json={"email": "bob@example.com", "password": "Bob-Secret-Pass-11!"},
    )
    csrf1 = l1.json()["csrf_token"]
    csrf2 = _bootstrap_csrf(client2)
    l2 = client2.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf2},
        json={"email": "bob@example.com", "password": "Bob-Secret-Pass-11!"},
    )
    csrf2 = l2.json()["csrf_token"]

    # Seed a migration_history row for Bob to verify preservation on delete
    with SessionLocal() as db:
        bob = db.execute(select(User).where(User.email == "bob@example.com")).scalar_one()
        bob_id = bob.id
        db.add(
            MigrationHistory(
                user_id=bob.id,
                run_type="MIGRATE_AND_VALIDATE",
                mode="MODE1",
                source_db_type="sqlite",
                target_db_type="sqlite",
                source_db_name="src",
                target_db_name="tgt",
                status="SUCCESS",
            )
        )
        db.commit()

    # Edit display_name
    p_res = client1.patch(
        "/api/profile",
        headers={"X-CSRF-Token": csrf1},
        json={"display_name": "Bob Updated"},
    )
    assert p_res.status_code == 200
    assert p_res.json()["user"]["display_name"] == "Bob Updated"

    # Change email: reject duplicate email generically; old email stays active until confirmed
    dup_ce = client1.post(
        "/api/profile/change-email",
        headers={"X-CSRF-Token": csrf1},
        json={"new_email": "taken@example.com", "current_password": "Bob-Secret-Pass-11!"},
    )
    assert dup_ce.status_code == 400

    ce = client1.post(
        "/api/profile/change-email",
        headers={"X-CSRF-Token": csrf1},
        json={"new_email": "bob.new@example.com", "current_password": "Bob-Secret-Pass-11!"},
    )
    assert ce.status_code == 200
    confirm_tok = _extract_token_from_output(capsys.readouterr().out)
    assert client1.get("/api/auth/me").json()["user"]["email"] == "bob@example.com"

    conf_res = client1.post(
        "/api/profile/confirm-email-change",
        headers={"X-CSRF-Token": csrf1},
        json={"token": confirm_tok},
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["user"]["email"] == "bob.new@example.com"
    assert "To: bob@example.com" in capsys.readouterr().out

    # Change password revokes client2 session while keeping client1 active
    cp = client1.post(
        "/api/profile/change-password",
        headers={"X-CSRF-Token": csrf1},
        json={"current_password": "Bob-Secret-Pass-11!", "new_password": "Bob-New-Pass-22!"},
    )
    assert cp.status_code == 200
    assert "password was changed" in capsys.readouterr().out.lower()
    assert client1.get("/api/auth/me").json()["authenticated"] is True
    assert client2.get("/api/auth/me").json()["authenticated"] is False

    # Session expiry invalidates session cleanly
    l2_again = client2.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf2},
        json={"email": "bob.new@example.com", "password": "Bob-New-Pass-22!"},
    )
    assert l2_again.status_code == 200
    raw_sess2 = client2.cookies.get("dbm_session")
    assert raw_sess2
    with SessionLocal() as db:
        sess2 = db.execute(
            select(UserSession).where(UserSession.token_hash == hash_token(raw_sess2))
        ).scalar_one()
        sess2.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client2.get("/api/auth/me").json()["authenticated"] is False

    # Account deletion requires current password + "DELETE", sends notice, anonymizes & keeps history
    assert (
        client1.request(
            "DELETE",
            "/api/profile",
            headers={"X-CSRF-Token": csrf1},
            json={"current_password": "Bob-New-Pass-22!", "confirm_text": "NOPE"},
        ).status_code
        == 400
    )
    del_res = client1.request(
        "DELETE",
        "/api/profile",
        headers={"X-CSRF-Token": csrf1},
        json={"current_password": "Bob-New-Pass-22!", "confirm_text": "DELETE"},
    )
    assert del_res.status_code == 200
    del_email_out = capsys.readouterr().out
    assert "To: bob.new@example.com" in del_email_out
    assert "deleted" in del_email_out.lower()
    assert client1.get("/api/auth/me").json()["authenticated"] is False

    with SessionLocal() as db:
        deleted_bob = db.get(User, bob_id)
        assert deleted_bob is not None
        assert deleted_bob.deleted_at is not None
        assert deleted_bob.is_active is False
        assert deleted_bob.display_name == "Deleted User"
        assert deleted_bob.email == f"deleted-{bob_id}@anonymized.invalid"
        assert db.execute(select(MigrationHistory).where(MigrationHistory.user_id == bob_id)).scalar_one() is not None
        logs = db.execute(select(ActivityLog).where(ActivityLog.user_id == bob_id)).scalars().all()
        assert len(logs) >= 4
        # Ensure secrets never appear in activity_logs
        for entry in logs:
            s = str(entry.details)
            assert "Bob-Secret-Pass-11!" not in s
            assert "Bob-New-Pass-22!" not in s
