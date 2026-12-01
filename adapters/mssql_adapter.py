"""Microsoft SQL Server database adapter."""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import URL

from adapters.base import SQLAlchemyBaseAdapter


class MSSQLAdapter(SQLAlchemyBaseAdapter):
    """Adapter for Microsoft SQL Server using pymssql or pyodbc."""

    dialect_name = "mssql"
    driver_name = "mssql+pymssql"
    default_port = 1433
    case_sensitivity = "preserving"

    def _build_url(self) -> URL:
        odbc_driver = self.config.extra.get("odbc_driver")
        if odbc_driver:
            return URL.create(
                drivername="mssql+pyodbc",
                username=self.config.user or None,
                password=self.config.password or None,
                host=self.config.host or "localhost",
                port=self.config.port or self.default_port,
                database=self.config.database or None,
                query={
                    "driver": odbc_driver,
                    "TrustServerCertificate": "yes",
                },
            )
        return URL.create(
            drivername=self.driver_name,
            username=self.config.user or None,
            password=self.config.password or None,
            host=self.config.host or "localhost",
            port=self.config.port or self.default_port,
            database=self.config.database or None,
        )

    def quote_identifier(self, identifier: str) -> str:
        escaped = identifier.replace("]", "]]")
        return f"[{escaped}]"
