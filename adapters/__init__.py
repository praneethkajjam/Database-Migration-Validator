"""Adapter registry and factory functions."""

from __future__ import annotations

from adapters.base import ConnectionConfig, DatabaseAdapter
from adapters.mssql_adapter import MSSQLAdapter
from adapters.mysql_adapter import MySQLAdapter
from adapters.oracle_adapter import OracleAdapter
from adapters.postgres_adapter import PostgresAdapter
from adapters.sqlite_adapter import SQLiteAdapter

ADAPTER_REGISTRY: dict[str, type[DatabaseAdapter]] = {
    "mysql": MySQLAdapter,
    "mariadb": MySQLAdapter,
    "postgres": PostgresAdapter,
    "postgresql": PostgresAdapter,
    "mssql": MSSQLAdapter,
    "sqlserver": MSSQLAdapter,
    "oracle": OracleAdapter,
    "sqlite": SQLiteAdapter,
}


def get_supported_databases() -> list[str]:
    """Return canonical display keys for supported database engines."""
    return ["sqlite", "mysql", "postgres", "mssql", "oracle"]


def get_adapter(config: ConnectionConfig) -> DatabaseAdapter:
    """Instantiate the appropriate DatabaseAdapter for config.db_type."""
    key = config.db_type.strip().lower()
    adapter_cls = ADAPTER_REGISTRY.get(key)
    if adapter_cls is None:
        supported = ", ".join(sorted(ADAPTER_REGISTRY))
        raise ValueError(
            f"Unsupported database type '{config.db_type}'. Supported: {supported}"
        )
    return adapter_cls(config)
