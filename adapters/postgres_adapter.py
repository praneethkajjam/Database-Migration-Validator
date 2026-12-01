"""PostgreSQL database adapter."""

from __future__ import annotations

from adapters.base import SQLAlchemyBaseAdapter


class PostgresAdapter(SQLAlchemyBaseAdapter):
    """Adapter for PostgreSQL using psycopg2-binary."""

    dialect_name = "postgres"
    driver_name = "postgresql+psycopg2"
    default_port = 5432
    case_sensitivity = "lower"
