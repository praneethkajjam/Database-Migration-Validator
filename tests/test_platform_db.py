"""Tests for Phase 2 platform configuration, PostgreSQL schema, Alembic migrations, and /health."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from platform_db.config import (
    PlatformSettings,
    normalize_database_url,
    reload_settings,
    safe_startup_summary,
)
from platform_db.database import (
    build_alembic_config,
    dispose_all_engines,
    rollback_migrations,
    run_migrations,
)
from platform_db.models import (
    ActivityLog,
    AuditLog,
    AuthToken,
    MigrationHistory,
    User,
    UserSession,
)
from web.main import app


DEFAULT_DOCKER_PLATFORM_DB_URL = (
    "postgresql+psycopg2://platform_migrator:platform_pass@localhost:5433/platform_db"
)


def _platform_db_url_or_skip() -> str:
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
def _clean_platform_settings_cache(monkeypatch):
    yield
    dispose_all_engines()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    reload_settings()


def test_settings_loading_url_normalization_and_secret_masking(monkeypatch):
    """Settings load env vars, normalize postgres:// prefixes, and mask secrets everywhere."""
    assert normalize_database_url(None) is None
    assert normalize_database_url("   ") is None
    assert (
        normalize_database_url("postgres://user:pass@db.host:5432/app")
        == "postgresql+psycopg2://user:pass@db.host:5432/app"
    )
    assert (
        normalize_database_url("POSTGRESQL://user:pass@db.host:5432/app")
        == "postgresql+psycopg2://user:pass@db.host:5432/app"
    )
    assert (
        normalize_database_url("postgresql+psycopg2://user:pass@db.host:5432/app")
        == "postgresql+psycopg2://user:pass@db.host:5432/app"
    )

    monkeypatch.setenv("DATABASE_URL", "postgres://secretuser:supersecret@localhost:5433/platform_db")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("SECRET_KEY", "top-secret-signing-key")
    monkeypatch.setenv("OWNER_EMAIL", "  Owner@Example.COM ")
    monkeypatch.setenv("SESSION_LIFETIME_HOURS", "72")
    monkeypatch.setenv("EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret_12345")
    monkeypatch.setenv("EMAIL_FROM", "noreply@example.com")

    settings = PlatformSettings(_env_file=None)
    assert settings.database_url == "postgresql+psycopg2://secretuser:supersecret@localhost:5433/platform_db"
    assert settings.app_env == "staging"
    assert settings.secret_key == "top-secret-signing-key"
    assert settings.owner_email == "owner@example.com"
    assert settings.session_lifetime_hours == 72
    assert settings.email_provider == "resend"
    assert settings.email_from == "noreply@example.com"
    assert settings.has_platform_db is True

    # Secrets must never appear in repr or startup summaries
    rendered_repr = repr(settings)
    summary_text = str(safe_startup_summary(settings))
    for secret in ("supersecret", "top-secret-signing-key", "re_secret_12345", "postgres://"):
        assert secret not in rendered_repr
        assert secret not in summary_text


def test_schema_privacy_and_offline_alembic_sql_generation(capsys):
    """Models omit external credential/host/row columns and Alembic emits valid upgrade/downgrade SQL."""
    forbidden_cols = {"password", "username", "user", "host", "hostname", "port", "connection_string", "rows"}
    for model in (MigrationHistory, ActivityLog, AuditLog):
        col_names = {c.name for c in model.__table__.columns}
        assert col_names.isdisjoint(forbidden_cols), (model.__tablename__, col_names & forbidden_cols)

    cfg = build_alembic_config("postgresql+psycopg2://user:pass@localhost:5433/platform_db")
    command.upgrade(cfg, "head", sql=True)
    command.downgrade(cfg, "20261218_0002:base", sql=True)
    captured = capsys.readouterr().out
    for table_name in ("users", "sessions", "auth_tokens", "migration_history", "activity_logs", "audit_log"):
        assert f"CREATE TABLE {table_name}" in captured
        assert f"DROP TABLE {table_name}" in captured


def test_health_endpoint_states_and_optional_db_mode(monkeypatch):
    """/health reports not configured, error, and connected without exposing URLs; existing app works with no DB."""
    client = TestClient(app)

    # 1. Not configured
    monkeypatch.setenv("DATABASE_URL", "")
    reload_settings()
    dispose_all_engines()
    r1 = client.get("/health")
    assert r1.status_code == 200
    assert r1.json() == {"status": "ok", "platform_db": "not configured"}

    # Existing Demo / defaults routes remain completely functional without DATABASE_URL
    assert client.get("/api/defaults").status_code == 200

    # 2. Unreachable / invalid target -> "error" with no secret leakage
    bad_url = "postgresql+psycopg2://secretuser:topsecretpass@127.0.0.1:59999/nope"
    monkeypatch.setenv("DATABASE_URL", bad_url)
    reload_settings()
    dispose_all_engines()
    r2 = client.get("/health")
    assert r2.status_code == 200
    assert r2.json() == {"status": "ok", "platform_db": "error"}
    assert "topsecretpass" not in r2.text
    assert "59999" not in r2.text

    # 3. Connected state (verified directly via mocked ping when Docker platform_db is absent)
    monkeypatch.setattr("web.main.check_platform_db_health", lambda: "connected")
    r3 = client.get("/health")
    assert r3.status_code == 200
    assert r3.json() == {"status": "ok", "platform_db": "connected"}


def test_platform_db_migrations_models_constraints_and_live_health(monkeypatch):
    """Live Docker platform_db: upgrade/rollback migrations, CRUD, FK/unique constraints, and /health."""
    db_url = _platform_db_url_or_skip()
    dispose_all_engines()

    # Clean slate then apply Alembic upgrade -> head
    rollback_migrations("base", database_url=db_url)
    run_migrations("head", database_url=db_url)

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {
            "users",
            "sessions",
            "auth_tokens",
            "migration_history",
            "activity_logs",
            "audit_log",
            "alembic_version",
        }.issubset(tables)

        from sqlalchemy.orm import sessionmaker

        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

        with SessionLocal() as db:
            user = User(
                email="Alice@Example.com",
                display_name="Alice",
                password_hash="$2b$12$examplehashvalue",
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            assert user.email == "alice@example.com"
            assert user.role == "USER"
            assert user.is_active is True

            now = datetime.now(timezone.utc)
            sess = UserSession(
                user_id=user.id,
                token_hash="sha256_sess_1",
                expires_at=now + timedelta(days=1),
                user_agent="pytest-agent",
            )
            tok = AuthToken(
                user_id=user.id,
                purpose="EMAIL_VERIFY",
                token_hash="sha256_tok_1",
                expires_at=now + timedelta(hours=1),
            )
            hist = MigrationHistory(
                user_id=user.id,
                run_type="MIGRATE_AND_VALIDATE",
                mode="MODE1",
                source_db_type="mysql",
                target_db_type="postgres",
                source_db_name="src_app",
                target_db_name="tgt_app",
                same_server=False,
                status="SUCCESS",
                total_tables=2,
                correct_tables=2,
                rows_processed=100,
                table_results=[{"table": "orders", "status": "Correct", "source_rows": 100, "target_rows": 100}],
            )
            act = ActivityLog(
                user_id=user.id,
                event_type="MIGRATION_RUN",
                status="SUCCESS",
                details={"source_db_type": "mysql", "target_db_type": "postgres"},
                ip_hash="sha256_ip_1",
            )
            audit = AuditLog(
                actor_user_id=user.id,
                action="ACCOUNT_CREATED",
                target_user_id=user.id,
                details={"role": "USER"},
            )
            db.add_all([sess, tok, hist, act, audit])
            db.commit()

            # Read back
            fetched_hist = db.get(MigrationHistory, hist.id)
            assert fetched_hist is not None
            assert fetched_hist.user_id == user.id
            assert len(fetched_hist.table_results) == 1

            # Append-only guard on AuditLog
            audit.action = "MODIFIED"
            with pytest.raises(ValueError, match="append-only"):
                db.flush()
            db.rollback()

            # Unique email constraint
            dup_user = User(email="alice@example.com", display_name="Dup", password_hash="x")
            db.add(dup_user)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # Unique session token_hash constraint
            dup_sess = UserSession(
                user_id=user.id,
                token_hash="sha256_sess_1",
                expires_at=now + timedelta(days=1),
            )
            db.add(dup_sess)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # Foreign key violation for non-existent user_id
            orphan_sess = UserSession(
                user_id=uuid.uuid4(),
                token_hash="sha256_orphan",
                expires_at=now + timedelta(days=1),
            )
            db.add(orphan_sess)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        # Verify live /health == "connected"
        monkeypatch.setenv("DATABASE_URL", db_url)
        reload_settings()
        dispose_all_engines()
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "platform_db": "connected"}

        # Rollback Alembic migrations -> base and verify tables removed cleanly
        dispose_all_engines()
        rollback_migrations("base", database_url=db_url)
        remaining_tables = set(inspect(engine).get_table_names())
        for table_name in ("users", "sessions", "auth_tokens", "migration_history", "activity_logs", "audit_log"):
            assert table_name not in remaining_tables
    finally:
        engine.dispose()
