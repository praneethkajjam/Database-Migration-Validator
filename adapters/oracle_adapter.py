"""Oracle Database adapter."""

from __future__ import annotations

from sqlalchemy.engine import URL

from adapters.base import SQLAlchemyBaseAdapter


class OracleAdapter(SQLAlchemyBaseAdapter):
    """Adapter for Oracle Database using python-oracledb."""

    dialect_name = "oracle"
    driver_name = "oracle+oracledb"
    default_port = 1521
    case_sensitivity = "upper"

    def _build_url(self) -> URL:
        service_name = self.config.extra.get("service_name") or self.config.database
        query = {"service_name": service_name} if service_name else {}
        return URL.create(
            drivername=self.driver_name,
            username=self.config.user or None,
            password=self.config.password or None,
            host=self.config.host or "localhost",
            port=self.config.port or self.default_port,
            query=query,
        )

    def _health_query(self) -> str:
        return "SELECT 1 FROM DUAL"
