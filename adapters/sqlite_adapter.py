"""SQLite database adapter."""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import URL

from adapters.base import SQLAlchemyBaseAdapter


class SQLiteAdapter(SQLAlchemyBaseAdapter):
    """Adapter for SQLite using Python's built-in sqlite3 driver."""

    dialect_name = "sqlite"
    driver_name = "sqlite"
    default_port = None
    case_sensitivity = "preserving"

    def _build_url(self) -> URL | str:
        db_path = self.config.database or ":memory:"
        if db_path == ":memory:":
            return "sqlite:///:memory:"
        return f"sqlite:///{db_path}"

    def _engine_kwargs(self) -> dict[str, Any]:
        return {
            "future": True,
            "connect_args": {"check_same_thread": False},
        }
