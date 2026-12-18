"""Central environment configuration for the multi-user platform."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_database_url(value: str | None) -> str | None:
    """Normalize Render/libpq PostgreSQL URLs to SQLAlchemy's psycopg2 dialect form.

    Converts ``postgres://`` and ``postgresql://`` prefixes (case-insensitively)
    to ``postgresql+psycopg2://`` and treats blank values as ``None``.
    """
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None

    lowered = cleaned.lower()
    if lowered.startswith("postgres://"):
        return "postgresql+psycopg2://" + cleaned[len("postgres://") :]
    if lowered.startswith("postgresql://"):
        return "postgresql+psycopg2://" + cleaned[len("postgresql://") :]
    return cleaned


class PlatformSettings(BaseSettings):
    """Application and platform database settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str | None = Field(default=None, validation_alias="DATABASE_URL", repr=False)
    app_env: Literal["local", "staging", "production"] = Field(
        default="local",
        validation_alias="APP_ENV",
    )
    secret_key: str | None = Field(default=None, validation_alias="SECRET_KEY", repr=False)
    owner_email: str | None = Field(default=None, validation_alias="OWNER_EMAIL")
    session_lifetime_hours: int = Field(
        default=168,
        gt=0,
        validation_alias="SESSION_LIFETIME_HOURS",
    )

    # Email service configuration (HTTPS API or local-only console)
    email_provider: str = Field(default="", validation_alias="EMAIL_PROVIDER")
    email_api_key: str | None = Field(default=None, validation_alias="EMAIL_API_KEY", repr=False)
    email_from: str = Field(default="", validation_alias="EMAIL_FROM")
    app_base_url: str = Field(default="http://localhost:8000", validation_alias="APP_BASE_URL")
    auth_required_override: bool | None = Field(default=None, validation_alias="AUTH_REQUIRED")
    allow_private_db_targets_override: bool | None = Field(
        default=None,
        validation_alias="ALLOW_PRIVATE_DB_TARGETS",
    )
    debug_raw: bool = Field(default=False, validation_alias="DEBUG")
    trusted_hosts_raw: str = Field(default="", validation_alias="TRUSTED_HOSTS")
    cors_origins_raw: str = Field(default="", validation_alias="CORS_ORIGINS")

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_db_url(cls, value: Any) -> str | None:
        if value is None:
            return None
        return normalize_database_url(str(value))

    @field_validator("app_env", mode="before")
    @classmethod
    def _normalize_app_env(cls, value: Any) -> str:
        if value is None or str(value).strip() == "":
            return "local"
        return str(value).strip().lower()

    @field_validator("secret_key", "email_api_key", mode="before")
    @classmethod
    def _empty_secret_to_none(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("owner_email", mode="before")
    @classmethod
    def _normalize_owner_email(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip().lower()
        return cleaned or None

    @field_validator("email_provider", "email_from", "trusted_hosts_raw", "cors_origins_raw", mode="before")
    @classmethod
    def _strip_string(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("app_base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str:
        if value is None:
            return "http://localhost:8000"
        cleaned = str(value).strip().rstrip("/")
        return cleaned or "http://localhost:8000"

    @field_validator("auth_required_override", "allow_private_db_targets_override", mode="before")
    @classmethod
    def _parse_optional_bool(cls, value: Any) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        cleaned = str(value).strip().lower()
        if cleaned == "":
            return None
        if cleaned in {"1", "true", "yes", "on"}:
            return True
        if cleaned in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"Invalid boolean for AUTH_REQUIRED: {value!r}")

    @property
    def auth_required(self) -> bool:
        """Return whether authentication is required for Mode 1 and Mode 2."""
        if self.auth_required_override is not None:
            return self.auth_required_override
        return self.app_env in ("staging", "production")

    @property
    def has_platform_db(self) -> bool:
        """Return True when a platform DATABASE_URL is configured."""
        return bool(self.database_url)

    @field_validator("debug_raw", mode="before")
    @classmethod
    def _parse_debug_bool(cls, value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, bool):
            return value
        cleaned = str(value).strip().lower()
        if cleaned in {"", "0", "false", "no", "off"}:
            return False
        if cleaned in {"1", "true", "yes", "on"}:
            return True
        raise ValueError(f"Invalid boolean for DEBUG: {value!r}")

    @property
    def debug(self) -> bool:
        """Return debug mode (always False in production)."""
        if self.app_env == "production":
            return False
        return bool(self.debug_raw)

    @property
    def trusted_hosts(self) -> list[str]:
        """Parse comma-separated TRUSTED_HOSTS list."""
        return [h.strip() for h in (self.trusted_hosts_raw or "").split(",") if h.strip()]

    @property
    def cors_origins(self) -> list[str]:
        """Parse comma-separated explicit CORS_ORIGINS list (empty = same-origin only)."""
        return [o.strip().rstrip("/") for o in (self.cors_origins_raw or "").split(",") if o.strip()]

    @property
    def allow_private_db_targets(self) -> bool:
        """Allow private/loopback external DB targets only in explicit local opt-in mode."""
        if self.app_env != "local":
            return False
        return bool(self.allow_private_db_targets_override)


@lru_cache(maxsize=1)
def get_settings() -> PlatformSettings:
    """Return cached platform settings."""
    return PlatformSettings()


def reload_settings() -> PlatformSettings:
    """Clear cached settings and reload from the current environment."""
    get_settings.cache_clear()
    return get_settings()


def validate_startup_configuration(settings: PlatformSettings | None = None) -> None:
    """Refuse startup on unsafe staging/production configuration."""
    cfg = settings or get_settings()
    if cfg.auth_required and not cfg.has_platform_db:
        raise RuntimeError(
            "AUTH_REQUIRED is true, but DATABASE_URL is not configured. "
            "Set DATABASE_URL to a PostgreSQL database (or set AUTH_REQUIRED=false for local development)."
        )
    if cfg.app_env == "production" and cfg.debug_raw:
        raise RuntimeError("DEBUG must be false when APP_ENV is 'production'.")
    if cfg.app_env in ("staging", "production") and "*" in cfg.cors_origins:
        raise RuntimeError("Wildcard '*' in CORS_ORIGINS is not allowed in staging or production.")


def safe_startup_summary(settings: PlatformSettings | None = None) -> dict[str, Any]:
    """Return non-sensitive startup metadata suitable for INFO logs (never exposes secrets)."""
    cfg = settings or get_settings()
    return {
        "app_env": cfg.app_env,
        "debug": cfg.debug,
        "app_base_url": cfg.app_base_url,
        "auth_required": cfg.auth_required,
        "platform_db": "configured (masked)" if cfg.has_platform_db else "not configured",
        "secret_key": "set (masked)" if cfg.secret_key else "not set",
        "owner_email_configured": bool(cfg.owner_email),
        "session_lifetime_hours": cfg.session_lifetime_hours,
        "trusted_hosts_count": len(cfg.trusted_hosts),
        "cors_origins_count": len(cfg.cors_origins),
        "email_provider": cfg.email_provider or "not configured",
        "email_api_key": "set (masked)" if cfg.email_api_key else "not set",
    }
