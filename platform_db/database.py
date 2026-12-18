"""PostgreSQL connection pooling, FastAPI session dependency, health checks, and CLI migrations."""

from __future__ import annotations

import argparse
from collections.abc import Generator
from pathlib import Path
from threading import Lock
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from platform_db.config import get_settings, normalize_database_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = PROJECT_ROOT / "alembic.ini"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

_ENGINE_LOCK = Lock()
_ENGINE_CACHE: dict[str, Engine] = {}
_SESSION_FACTORY_CACHE: dict[str, sessionmaker[Session]] = {}


def get_engine(database_url: str | None = None) -> Engine | None:
    """Return a pooled SQLAlchemy Engine for the platform PostgreSQL database, or None if unconfigured."""
    url = normalize_database_url(database_url) if database_url is not None else get_settings().database_url
    if not url:
        return None

    with _ENGINE_LOCK:
        engine = _ENGINE_CACHE.get(url)
        if engine is None:
            engine = create_engine(
                url,
                pool_pre_ping=True,
                pool_size=5,
                max_overflow=10,
                future=True,
            )
            _ENGINE_CACHE[url] = engine
        return engine


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session] | None:
    """Return a cached SQLAlchemy sessionmaker bound to the platform engine, or None if unconfigured."""
    url = normalize_database_url(database_url) if database_url is not None else get_settings().database_url
    if not url:
        return None

    with _ENGINE_LOCK:
        factory = _SESSION_FACTORY_CACHE.get(url)
        if factory is None:
            engine = _ENGINE_CACHE.get(url)
            if engine is None:
                engine = create_engine(
                    url,
                    pool_pre_ping=True,
                    pool_size=5,
                    max_overflow=10,
                    future=True,
                )
                _ENGINE_CACHE[url] = engine
            factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
            _SESSION_FACTORY_CACHE[url] = factory
        return factory


def dispose_all_engines() -> None:
    """Dispose and clear cached platform engines (used during test cleanup/reconfiguration)."""
    with _ENGINE_LOCK:
        for engine in _ENGINE_CACHE.values():
            engine.dispose()
        _ENGINE_CACHE.clear()
        _SESSION_FACTORY_CACHE.clear()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional platform DB session."""
    factory = get_session_factory()
    if factory is None:
        raise HTTPException(status_code=503, detail="Platform database is not configured.")
    db = factory()
    try:
        yield db
    finally:
        db.close()


def check_platform_db_health(database_url: str | None = None) -> str:
    """Return ``'not configured'``, ``'connected'``, or ``'error'`` without exposing connection details."""
    url = normalize_database_url(database_url) if database_url is not None else get_settings().database_url
    if not url:
        return "not configured"
    try:
        engine = get_engine(url)
        if engine is None:
            return "not configured"
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "connected"
    except Exception:
        return "error"


def build_alembic_config(database_url: str | None = None) -> AlembicConfig:
    """Construct an Alembic Config pointing at ``platform_db/migrations``."""
    cfg = AlembicConfig(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    url = normalize_database_url(database_url) if database_url is not None else get_settings().database_url
    if url:
        # Escape '%' for configparser interpolation inside Alembic Config.
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def run_migrations(revision: str = "head", database_url: str | None = None) -> None:
    """Apply platform database migrations via Alembic (CLI/manual invocation only)."""
    url = normalize_database_url(database_url) if database_url is not None else get_settings().database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not configured; cannot run platform migrations.")
    cfg = build_alembic_config(url)
    command.upgrade(cfg, revision)


def rollback_migrations(revision: str = "base", database_url: str | None = None) -> None:
    """Roll back platform database migrations via Alembic (for CLI or test verification)."""
    url = normalize_database_url(database_url) if database_url is not None else get_settings().database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not configured; cannot roll back platform migrations.")
    cfg = build_alembic_config(url)
    command.downgrade(cfg, revision)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for applying or rolling back platform DB migrations."""
    parser = argparse.ArgumentParser(description="Manage platform PostgreSQL Alembic migrations.")
    parser.add_argument("action", choices=["upgrade", "downgrade"], nargs="?", default="upgrade")
    parser.add_argument("revision", nargs="?", default=None)
    args = parser.parse_args(argv)

    if args.action == "upgrade":
        run_migrations(revision=args.revision or "head")
    else:
        rollback_migrations(revision=args.revision or "base")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
