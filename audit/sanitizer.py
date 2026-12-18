"""Strict sanitization helpers ensuring passwords, tokens, DSNs, and row data never enter logs."""

from __future__ import annotations

import re
from typing import Any

# Keys completely blocked from persisted JSONB metadata.
FORBIDDEN_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "pass",
        "secret",
        "secret_key",
        "token",
        "raw_token",
        "token_hash",
        "session_id",
        "session_token",
        "csrf_token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "connection_string",
        "conn_str",
        "dsn",
        "database_url",
        "url",
        "uri",
        "host",
        "hostname",
        "port",
        "username",
        "user",
        "credentials",
        "row_data",
        "rows",
        "sample_rows",
        "table_data",
        "sql",
        "query",
        "params",
        "query_params",
        "bind_params",
    }
)

_URI_CREDS_RE = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^/\s:@]+):([^/\s@]+)@([^\s/]+)",
    re.IGNORECASE,
)
_KV_SECRET_RE = re.compile(
    r"\b(password|passwd|pwd|secret|token|api_key|apikey|access_key|uid)\s*=\s*([^\s;,&'\"]+|'[^']*'|\"[^\"]*\")",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9\-._~+/=]+", re.IGNORECASE)
_SQL_VALUES_RE = re.compile(r"\bVALUES\s*\([^)]*\)", re.IGNORECASE)


def sanitize_error_message(
    raw: Any,
    *explicit_secrets: str | None,
    max_length: int = 400,
) -> str | None:
    """Scrub credentials, connection URIs, secrets, and SQL row values from error text."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None

    for secret in explicit_secrets:
        if secret:
            text = text.replace(secret, "***")

    text = _URI_CREDS_RE.sub(r"\1***:***@***", text)
    text = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}=***", text)
    text = _BEARER_RE.sub(lambda m: f"{m.group(1)} ***", text)
    text = _SQL_VALUES_RE.sub("VALUES (***)", text)
    text = re.sub(r"[\r\n\t]+", " ", text).strip()

    if len(text) > max_length:
        return text[: max_length - 3].rstrip() + "..."
    return text


def sanitize_metadata(
    value: Any,
    *explicit_secrets: str | None,
    _depth: int = 0,
) -> Any:
    """Recursively remove forbidden keys and redact secrets from JSONB metadata."""
    if _depth > 6:
        return "***"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitize_error_message(value, *explicit_secrets, max_length=300) or ""
    if isinstance(value, list):
        return [sanitize_metadata(item, *explicit_secrets, _depth=_depth + 1) for item in value[:50]]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k).strip()
            if key_str.lower() in FORBIDDEN_METADATA_KEYS:
                continue
            cleaned[key_str] = sanitize_metadata(v, *explicit_secrets, _depth=_depth + 1)
        return cleaned
    return sanitize_error_message(str(value), *explicit_secrets, max_length=300)


def sanitize_validation_summary(summary: dict[str, Any] | None) -> dict[str, Any] | None:
    """Keep only safe aggregate counts from validation results (no row values or secrets)."""
    if not summary or not isinstance(summary, dict):
        return None
    allowed_keys = (
        "total_tables",
        "correct_tables",
        "partial_tables",
        "failed_tables",
        "success_pct",
        "extra_target_tables_count",
        "rows_processed",
    )
    cleaned: dict[str, Any] = {}
    for k in allowed_keys:
        if k in summary and summary[k] is not None:
            cleaned[k] = summary[k]
    return cleaned or None
