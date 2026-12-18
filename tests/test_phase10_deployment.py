"""Phase 10 staging/production configuration, HSTS, Blueprint, and migration chain checks."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from platform_db.config import (  # noqa: E402
    PlatformSettings,
    reload_settings,
    safe_startup_summary,
    validate_startup_configuration,
)
from platform_db.database import build_alembic_config  # noqa: E402
from web.main import app  # noqa: E402


def test_production_debug_cors_trusted_hosts_and_secret_masking() -> None:
    prod_db = "postgresql+psycopg2://u:SuperSecret@prod-db.example:5432/platform"
    bad_debug = PlatformSettings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL=prod_db,
        DEBUG="true",
        SECRET_KEY="prod-secret-value-long-enough",
    )
    assert bad_debug.debug is False
    with pytest.raises(RuntimeError, match="DEBUG"):
        validate_startup_configuration(bad_debug)

    bad_cors = PlatformSettings(
        _env_file=None,
        APP_ENV="staging",
        DATABASE_URL=prod_db,
        CORS_ORIGINS="*",
        SECRET_KEY="stg-secret-value-long-enough",
    )
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        validate_startup_configuration(bad_cors)

    good_stg = PlatformSettings(
        _env_file=None,
        APP_ENV="staging",
        DATABASE_URL=prod_db,
        DEBUG="false",
        TRUSTED_HOSTS="staging.onrender.com, localhost",
        CORS_ORIGINS="https://staging.onrender.com/",
        SECRET_KEY="stg-secret-value-long-enough",
        EMAIL_PROVIDER="resend",
        EMAIL_API_KEY="re_super_secret_key",
        EMAIL_FROM="noreply@example.com",
    )
    validate_startup_configuration(good_stg)
    assert good_stg.trusted_hosts == ["staging.onrender.com", "localhost"]
    assert good_stg.cors_origins == ["https://staging.onrender.com"]
    assert good_stg.allow_private_db_targets is False
    summary = str(safe_startup_summary(good_stg))
    for secret in ("SuperSecret", "stg-secret-value-long-enough", "re_super_secret_key"):
        assert secret not in summary


def test_hsts_header_enabled_outside_local(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)
    monkeypatch.setenv("APP_ENV", "local")
    reload_settings()
    r_local = client.get("/health")
    assert "Strict-Transport-Security" not in r_local.headers

    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    reload_settings()
    try:
        r_stg = client.get("/health")
        assert "max-age=" in r_stg.headers.get("Strict-Transport-Security", "")
    finally:
        monkeypatch.delenv("AUTH_REQUIRED", raising=False)
        monkeypatch.setenv("APP_ENV", "local")
        reload_settings()


def test_render_staging_blueprint_and_alembic_head_sql(capsys: pytest.CaptureFixture[str]) -> None:
    blueprint = (PROJECT_ROOT / "render.staging.yaml").read_text(encoding="utf-8")
    assert "branch: multiuser-platform" in blueprint
    assert "dmv-staging-db" in blueprint
    assert "db-migration-validator-staging" in blueprint
    assert "healthCheckPath: /health" in blueprint
    assert "value: staging" in blueprint
    assert 'value: "false"' in blueprint
    assert 'value: "true"' in blueprint
    assert "python -m alembic upgrade head" in blueprint
    assert "database-migration-validator.onrender.com" not in blueprint
    assert "postgresql://" not in blueprint
    assert "postgres://" not in blueprint

    cfg = build_alembic_config("postgresql+psycopg2://u:p@localhost:5433/platform_db")
    command.upgrade(cfg, "head", sql=True)
    command.downgrade(cfg, "head:base", sql=True)
    out = capsys.readouterr().out
    assert "20261218_0001" in out
    assert "20261218_0002" in out
    assert "20261218_0003" in out
    assert "created_by_app" in out
    assert "extra_target_tables" in out
