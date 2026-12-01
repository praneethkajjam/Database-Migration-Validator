"""MySQL / MariaDB database adapter."""

from __future__ import annotations

from typing import Any

from sqlalchemy.engine import URL

from adapters.base import SQLAlchemyBaseAdapter


class MySQLAdapter(SQLAlchemyBaseAdapter):
    """Adapter for MySQL and MariaDB using pymysql."""

    dialect_name = "mysql"
    driver_name = "mysql+pymysql"
    default_port = 3306
    case_sensitivity = "preserving"

    def _build_url(self) -> URL:
        return URL.create(
            drivername=self.driver_name,
            username=self.config.user or None,
            password=self.config.password or None,
            host=self.config.host or "localhost",
            port=self.config.port or self.default_port,
            database=self.config.database or None,
            query={"charset": "utf8mb4"},
        )

    def quote_identifier(self, identifier: str) -> str:
        escaped = identifier.replace("`", "``")
        return f"`{escaped}`"
