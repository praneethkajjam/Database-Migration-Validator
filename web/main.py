"""FastAPI backend for the Generic Database Migration Validator."""

from __future__ import annotations

import csv
import io
import logging
import os
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from adapters import get_adapter, get_supported_databases  # noqa: E402
from adapters.base import ConnectionConfig  # noqa: E402
from migrate import MigrationEngine, TableMigrationResult  # noqa: E402
from validate import (  # noqa: E402
    STATUS_CORRECT,
    STATUS_FAILED,
    STATUS_PARTIAL,
    MigrationValidator,
    TableValidationResult,
)
from web.history_store import (  # noqa: E402
    HistoryStore,
    SQLiteHistoryAdapter,
    scrub_secrets,
)
from web.sample_data import (  # noqa: E402
    DEFAULT_SAMPLE_DB_NAME,
    DEFAULT_TARGET_DB_NAME,
    DEMO_DIR_NAME,
    DEMO_FAILED_EXPLANATION,
    DEMO_SIZE_PRESETS,
    build_manual_check_info,
    break_demo_target_database,
    create_demo_databases,
    create_empty_target_database,
    detect_same_server,
    drop_demo_database,
    fetch_server_fingerprint,
    generate_sample_data_sql,
    get_demo_size_info,
    inspect_database_tables,
    normalize_demo_size,
    provision_sample_database,
    reset_demo_directory,
    resolve_target_database_plan,
    test_target_connection_optional_db,
)
from platform_db.config import (  # noqa: E402
    get_settings,
    safe_startup_summary,
    validate_startup_configuration,
)
from platform_db.database import check_platform_db_health, get_session_factory  # noqa: E402
from audit.router import router as activity_router  # noqa: E402
from audit.sanitizer import sanitize_error_message  # noqa: E402
from audit.service import log_activity  # noqa: E402
from auth.admin_router import router as admin_router  # noqa: E402
from auth.rbac import ROLE_ADMIN, ROLE_OWNER, assert_owns_resource, sync_owner_role  # noqa: E402
from auth.router import router as auth_router  # noqa: E402
from auth.user_router import router as user_router  # noqa: E402
from platform_db.models import MigrationHistory  # noqa: E402
from auth.service import (  # noqa: E402
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    AuthError,
    ensure_csrf_token_for_request,
    extract_client_ip,
    resolve_session_and_user,
    validate_csrf_for_request,
)

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)
logger.info("Platform configuration: %s", safe_startup_summary())

STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "postgres": 5432,
    "mssql": 1433,
    "oracle": 1521,
}

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

_PROTECTED_API_EXACT = {
    "/api/target-plan",
    "/api/test-connection",
    "/api/migrate",
    "/api/validate",
    "/api/retry-failed",
    "/api/history",
}
_PROTECTED_API_PREFIXES = ("/api/history/", "/api/mode2/")
_DEMO_OR_MODE_SHARED_READS = {
    "/api/results",
    "/api/manual-check",
    "/api/verify.sql",
    "/api/sample-data.sql",
    "/api/report.csv",
    "/api/report.json",
}


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    validate_startup_configuration()
    settings = get_settings()
    if settings.has_platform_db and settings.owner_email:
        factory = get_session_factory()
        if factory is not None:
            try:
                with factory() as db:
                    sync_owner_role(db, settings)
            except Exception as exc:
                logger.warning("Skipping OWNER_EMAIL sync during startup: %s", type(exc).__name__)
    yield


app = FastAPI(
    title="Database Migration Validator API",
    description="FastAPI backend for cross-dialect database migration and validation.",
    version="1.0.0",
    lifespan=_app_lifespan,
)

app.include_router(auth_router)
app.include_router(user_router)
app.include_router(admin_router)
app.include_router(activity_router)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _apply_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Content-Security-Policy", CSP_HEADER)
    return response


@app.middleware("http")
async def security_auth_and_csrf_middleware(request: Request, call_next: Any) -> Response:
    """Enforce security headers, optional AUTH_REQUIRED access rules, and CSRF protection."""
    path = request.url.path
    if path.startswith("/static/") or path == "/health":
        response = await call_next(request)
        return _apply_security_headers(response)

    settings = get_settings()
    has_session_cookie = SESSION_COOKIE_NAME in request.cookies
    is_auth_router_path = path.startswith("/api/auth/") or path.startswith("/api/profile")

    session = None
    user = None
    if (settings.auth_required or has_session_cookie) and not is_auth_router_path:
        session, user = resolve_session_and_user(request, settings=settings, slide_expiry=False)

    # AUTH_REQUIRED route gating (Mode 1 & Mode 2 require verified login; Demo/landing stay public)
    if settings.auth_required and user is None and not is_auth_router_path:
        if path in _PROTECTED_API_EXACT or path.startswith(_PROTECTED_API_PREFIXES):
            return _apply_security_headers(
                JSONResponse(status_code=401, content={"detail": "Authentication required."})
            )
        if path.startswith("/api/migrate/"):
            job_id = path[len("/api/migrate/") :]
            with STATE.lock:
                job = STATE.jobs.get(job_id)
                is_demo_job = bool(job and job.get("is_demo"))
            if not is_demo_job:
                return _apply_security_headers(
                    JSONResponse(status_code=401, content={"detail": "Authentication required."})
                )
        if path in _DEMO_OR_MODE_SHARED_READS:
            with STATE.lock:
                allow_public = bool(STATE.is_demo or STATE.current_mode == "mode3")
            if not allow_public:
                return _apply_security_headers(
                    JSONResponse(status_code=401, content={"detail": "Authentication required."})
                )

    # CSRF check on non-auth state-changing requests whenever an auth session cookie is present
    if (
        not is_auth_router_path
        and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and has_session_cookie
    ):
        try:
            validate_csrf_for_request(request, session, settings)
        except AuthError as exc:
            return _apply_security_headers(
                JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
            )

    response = await call_next(request)
    return _apply_security_headers(response)


# ---------------------------------------------------------------------------
# Pydantic request/response schemas
# ---------------------------------------------------------------------------


class ConnectionPayload(BaseModel):
    """Database connection parameters submitted by the UI or API client."""

    db_type: str = ""
    host: str = ""
    port: int | None = None
    user: str = ""
    password: str = ""
    database: str = ""
    role: str | None = None
    target_folder: str | None = None
    peer: "ConnectionPayload | None" = None

    @field_validator("port", mode="before")
    @classmethod
    def _coerce_port(cls, value: Any) -> int | None:
        if value is None or value == "":
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            return int(stripped)
        return int(value)

    def to_connection_config(self) -> ConnectionConfig:
        """Convert request payload into an adapter ConnectionConfig."""
        dialect = self.db_type.strip().lower()
        extra: dict[str, Any] = {}
        if dialect == "oracle" and self.database:
            extra["service_name"] = self.database
        return ConnectionConfig(
            db_type=dialect,
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            extra=extra,
        )


def _sanitize_secret(text: str, *secrets: str) -> str:
    """Mask any non-empty secret strings before logging or returning errors."""
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


class ModeSwitchRequest(BaseModel):
    """Request body for updating the active UI mode."""

    mode: str | None = "mode1"


class DemoStartRequest(BaseModel):
    """Optional request body for Mode 3 demo size selection."""

    size: str = "small"


class TargetPlanRequest(BaseModel):
    """Request body for resolving optional target DB naming & same-server collision checks."""

    source: ConnectionPayload
    target: ConnectionPayload
    target_folder: str | None = None


class MigrateRequest(BaseModel):
    """Request body for starting a migration or retry job."""

    source: ConnectionPayload | None = None
    target: ConnectionPayload | None = None
    selected_tables: list[str] | None = None
    batch_size: int = Field(default=1000, ge=50, le=50000)
    target_folder: str | None = None
    confirm_create: bool | None = None
    existing_table_policy: str = "replace"  # "replace" | "skip"
    app_mode: str | None = None


class ValidateRequest(BaseModel):
    """Request body for running post-migration validation."""

    source: ConnectionPayload | None = None
    target: ConnectionPayload | None = None
    selected_tables: list[str] | None = None
    sample_size: int = Field(default=100, ge=1, le=5000)
    app_mode: str | None = None


class CreateSampleDbRequest(BaseModel):
    """Request body for Mode 2 server sample-database or empty-target creation."""

    server: ConnectionPayload
    database_name: str | None = None
    role: str = "source"  # "source" | "target"
    seed_data: bool | None = None
    replace_existing: bool = False


# ---------------------------------------------------------------------------
# Thread-safe in-memory state
# ---------------------------------------------------------------------------


class _AppState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.migration_results: list[TableMigrationResult] = []
        self.validation_results: list[TableValidationResult] = []
        self.generated_at: str | None = None
        self.last_source: ConnectionConfig | None = None
        self.last_target: ConnectionConfig | None = None
        self.is_demo: bool = False
        self.run_mode: str | None = None
        self.run_id: str | None = None
        self.extra_target_tables: list[str] = []
        self.created_demo_databases: list[dict[str, Any]] = []
        self.server_fingerprints: dict[tuple[str, str, int | None], dict[str, Any]] = {}
        self.target_database_name: str | None = None
        self.database_created: bool = False
        self.same_server: bool = False
        self.created_by_app: bool = False
        self.current_mode: str = "mode1"
        self.demo_metrics: dict[str, Any] | None = None
        self.demo_baseline_summary: dict[str, Any] | None = None
        self.demo_break_changes: list[dict[str, Any]] = []


STATE = _AppState()
HISTORY_STORE: HistoryStore = SQLiteHistoryAdapter()


def _normalize_mode(mode: str | None) -> str:
    raw = (mode or "mode1").strip().lower()
    if raw in {"demo", "mode3"}:
        return "mode3"
    if raw == "mode2":
        return "mode2"
    if raw == "landing":
        return "landing"
    return "mode1"


def _require_mode1(explicit_mode: str | None = None) -> None:
    active = _normalize_mode(explicit_mode) if explicit_mode is not None else STATE.current_mode
    if active in {"mode2", "mode3"}:
        raise HTTPException(
            status_code=403,
            detail="History is available only in Mode 1.",
        )


def _empty_connection_dict() -> dict[str, Any]:
    return {
        "db_type": "",
        "host": "",
        "port": None,
        "user": "",
        "password": "",
        "database": "",
    }


def _resolve_configs(
    source_payload: ConnectionPayload | None,
    target_payload: ConnectionPayload | None,
) -> tuple[ConnectionConfig, ConnectionConfig]:
    with STATE.lock:
        last_src = STATE.last_source
        last_tgt = STATE.last_target

    src_cfg = source_payload.to_connection_config() if source_payload is not None else last_src
    tgt_cfg = target_payload.to_connection_config() if target_payload is not None else last_tgt

    if src_cfg is None or not src_cfg.db_type or tgt_cfg is None or not tgt_cfg.db_type:
        raise HTTPException(
            status_code=400,
            detail="Source and target connection details are required.",
        )

    with STATE.lock:
        STATE.last_source = src_cfg
        STATE.last_target = tgt_cfg
    return src_cfg, tgt_cfg


def _status_category(status: str) -> str:
    if status == STATUS_CORRECT:
        return "correct"
    if status == STATUS_PARTIAL:
        return "partial"
    return "failed"


def _normalize_validation_results(
    val_results: list[TableValidationResult],
) -> list[TableValidationResult]:
    """Ensure consistent missing-table failure message without duplicating validation logic."""
    for res in val_results:
        if (
            res.status == STATUS_FAILED
            and res.error_message == "Table does not exist on target database."
        ):
            res.error_message = "Table missing in target"
    return val_results


def _compute_extra_target_tables(src: Any, tgt: Any) -> list[str]:
    """Return tables present on target that do not exist on source."""
    try:
        src_lower = {t.lower() for t in src.list_tables()}
        return [t for t in tgt.list_tables() if t.lower() not in src_lower]
    except Exception:
        return []


def _fingerprint_key(cfg: ConnectionConfig) -> tuple[str, str, int | None]:
    dialect = (cfg.db_type or "").strip().lower()
    host = (cfg.host or "").strip().lower() or "localhost"
    port = cfg.port or DEFAULT_PORTS.get(dialect)
    return (dialect, host, port)


def _store_fingerprint(cfg: ConnectionConfig, fp: dict[str, Any] | None) -> None:
    if not fp:
        return
    with STATE.lock:
        STATE.server_fingerprints[_fingerprint_key(cfg)] = fp


def _get_cached_fingerprint(cfg: ConnectionConfig) -> dict[str, Any] | None:
    with STATE.lock:
        return STATE.server_fingerprints.get(_fingerprint_key(cfg))


def _build_results_payload(
    val_results: list[TableValidationResult],
    mig_results: list[TableMigrationResult],
    generated_at: str | None,
    is_demo: bool = False,
    src_cfg: ConnectionConfig | None = None,
    tgt_cfg: ConnectionConfig | None = None,
    run_mode: str | None = None,
    run_id: str | None = None,
    extra_target_tables: list[str] | None = None,
    target_database_name: str | None = None,
    database_created: bool = False,
    same_server: bool = False,
    created_by_app: bool = False,
    demo_metrics: dict[str, Any] | None = None,
    demo_baseline_summary: dict[str, Any] | None = None,
    demo_break_changes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    total_tables = len(val_results)
    correct_count = sum(1 for r in val_results if r.status == STATUS_CORRECT)
    partial_count = sum(1 for r in val_results if r.status == STATUS_PARTIAL)
    failed_count = sum(1 for r in val_results if r.status == STATUS_FAILED)
    success_pct = round((correct_count / total_tables) * 100, 1) if total_tables else 0.0

    mig_map = {m.table_name: m for m in mig_results}
    rows: list[dict[str, Any]] = []
    for r in val_results:
        m = mig_map.get(r.table_name)
        item = r.to_dict()
        cat = _status_category(r.status)
        item["status_category"] = cat
        item["duration_seconds"] = m.duration_seconds if m else None
        item["migration_status"] = m.status if m else None
        item["error_notes"] = r.error_message or (m.error_message if m else "")
        diff_parts: list[str] = []
        if r.source_rows != r.target_rows:
            diff_parts.append(
                f"Rows: {r.source_rows:,} -> {r.target_rows:,} ({r.target_rows - r.source_rows:+d})"
            )
        if r.sample_mismatches > 0:
            diff_parts.append(
                f"Values: {r.sample_mismatches}/{r.sample_checked} sampled row(s) differ"
            )
        elif not r.aggregates_match:
            diff_parts.append("Values: column aggregate mismatch")
        item["row_diff"] = r.target_rows - r.source_rows
        item["diff_summary"] = "; ".join(diff_parts)
        item["demo_note"] = (
            DEMO_FAILED_EXPLANATION if (is_demo and cat == "failed") else ""
        )
        rows.append(item)

    manual_check = (
        build_manual_check_info(
            src_cfg, tgt_cfg, [r.table_name for r in val_results]
        )
        if (total_tables > 0 and src_cfg is not None and tgt_cfg is not None)
        else None
    )

    run_label = (
        "Migrated and validated"
        if run_mode == "migrated_and_validated"
        else ("Validated only" if run_mode == "validated_only" else "")
    )

    resolved_tgt_name = target_database_name or (tgt_cfg.database if tgt_cfg else None)
    current_summary = {
        "total_tables": total_tables,
        "transferred_correctly": correct_count,
        "partially_transferred": partial_count,
        "failed": failed_count,
        "success_pct": success_pct,
    }
    demo_comparison = (
        {
            "before": dict(demo_baseline_summary),
            "after": dict(current_summary),
            "changes": list(demo_break_changes or []),
        }
        if (is_demo and demo_baseline_summary is not None)
        else None
    )

    return {
        "has_results": total_tables > 0,
        "is_demo": is_demo,
        "run_mode": run_mode,
        "run_label": run_label,
        "run_id": run_id,
        "generated_at": generated_at,
        "extra_target_tables": list(extra_target_tables or []),
        "target_database_name": resolved_tgt_name,
        "database_created": bool(database_created),
        "same_server": bool(same_server),
        "created_by_app": bool(created_by_app),
        "demo_metrics": demo_metrics,
        "demo_comparison": demo_comparison,
        "summary": current_summary,
        "results": rows,
        "migration_results": [asdict(m) for m in mig_results],
        "manual_check": manual_check,
    }


def _update_job(job_id: str, **fields: Any) -> None:
    with STATE.lock:
        job = STATE.jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _merge_by_table(
    existing: list[Any],
    updates: list[Any],
) -> list[Any]:
    if not existing:
        return list(updates)
    update_map = {item.table_name: item for item in updates}
    merged = [update_map.pop(item.table_name, item) for item in existing]
    merged.extend(update_map.values())
    return merged


def _record_history_run(
    *,
    run_id: str,
    started_at: str,
    ended_at: str,
    duration_seconds: float,
    run_type: str,
    src_cfg: ConnectionConfig,
    tgt_cfg: ConnectionConfig,
    target_database_name: str | None,
    created_by_app: bool,
    same_server: bool,
    val_results: list[TableValidationResult],
    mig_results: list[TableMigrationResult],
    extra_target_tables: list[str] | None,
) -> None:
    """Persist a sanitized Mode 1 run record to history.db (never stores user or password)."""
    payload = _build_results_payload(
        val_results,
        mig_results,
        ended_at,
        is_demo=False,
        src_cfg=src_cfg,
        tgt_cfg=tgt_cfg,
        run_mode="migrated_and_validated" if run_type != "Validated only" else "validated_only",
        run_id=run_id,
        extra_target_tables=extra_target_tables,
        target_database_name=target_database_name,
        database_created=created_by_app,
        same_server=same_server,
        created_by_app=created_by_app,
    )
    sanitized_rows: list[dict[str, Any]] = []
    for row in payload["results"]:
        copied = dict(row)
        copied["error_message"] = scrub_secrets(
            copied.get("error_message") or "",
            src_cfg.password,
            tgt_cfg.password,
            src_cfg.user,
            tgt_cfg.user,
        )
        copied["error_notes"] = scrub_secrets(
            copied.get("error_notes") or "",
            src_cfg.password,
            tgt_cfg.password,
            src_cfg.user,
            tgt_cfg.user,
        )
        sanitized_rows.append(copied)

    HISTORY_STORE.save_run(
        {
            "run_id": run_id,
            "started_at": started_at,
            "ended_at": ended_at,
            "duration_seconds": duration_seconds,
            "run_type": run_type,
            "source": {
                "db_type": src_cfg.db_type,
                "host": "" if src_cfg.db_type == "sqlite" else (src_cfg.host or ""),
                "port": None if src_cfg.db_type == "sqlite" else src_cfg.port,
                "database": src_cfg.database or "",
            },
            "target": {
                "db_type": tgt_cfg.db_type,
                "host": "" if tgt_cfg.db_type == "sqlite" else (tgt_cfg.host or ""),
                "port": None if tgt_cfg.db_type == "sqlite" else tgt_cfg.port,
                "database": target_database_name or tgt_cfg.database or "",
                "created_by_app": bool(created_by_app),
            },
            "same_server": bool(same_server),
            "summary": payload["summary"],
            "results": sanitized_rows,
            "extra_target_tables": list(extra_target_tables or []),
            "app_version": app.version,
        }
    )


def _record_platform_migration_history(
    *,
    owner_user_id: str | None,
    run_id: str,
    run_type: str,
    effective_mode: str,
    src_cfg: ConnectionConfig,
    tgt_cfg: ConnectionConfig,
    target_database_name: str | None,
    same_server: bool,
    status: str,
    started_dt: datetime,
    finished_dt: datetime,
    duration_ms: int,
    val_results: list[TableValidationResult],
    rows_processed: int,
) -> None:
    """Persist a sanitized MigrationHistory row for authenticated PostgreSQL users (best-effort)."""
    if not owner_user_id or effective_mode == "mode3":
        return
    factory = get_session_factory()
    if factory is None:
        return
    try:
        user_uuid = uuid.UUID(str(owner_user_id))
        run_uuid = uuid.UUID(str(run_id))
    except (ValueError, TypeError):
        return

    safe_tables = [
        {
            "table_name": r.table_name,
            "status": r.status,
            "source_rows": int(getattr(r, "source_row_count", 0) or 0),
            "target_rows": int(getattr(r, "target_row_count", 0) or 0),
            "schema_status": "matched" if getattr(r, "schema_match", True) else "mismatch",
            "error_summary": sanitize_error_message(
                getattr(r, "error_notes", "") or "",
                src_cfg.password,
                tgt_cfg.password,
                src_cfg.user,
                tgt_cfg.user,
            )
            or "",
        }
        for r in val_results
    ]
    total_t = len(val_results)
    correct_t = sum(1 for r in val_results if r.status == STATUS_CORRECT)
    partial_t = sum(1 for r in val_results if r.status == STATUS_PARTIAL)
    failed_t = sum(1 for r in val_results if r.status == STATUS_FAILED)
    db_mode = "MODE2" if effective_mode == "mode2" else "MODE1"
    db_run_type = (
        "RETRY_FAILED"
        if run_type == "RETRY_FAILED"
        else ("VALIDATE_ONLY" if run_type == "VALIDATE_ONLY" else "MIGRATE_AND_VALIDATE")
    )

    try:
        with factory() as db:
            db.add(
                MigrationHistory(
                    id=run_uuid,
                    user_id=user_uuid,
                    run_type=db_run_type,
                    mode=db_mode,
                    source_db_type=(src_cfg.db_type or "").lower()[:32],
                    target_db_type=(tgt_cfg.db_type or "").lower()[:32],
                    source_db_name=Path(src_cfg.database).name
                    if src_cfg.db_type == "sqlite" and src_cfg.database
                    else (src_cfg.database or "")[:128],
                    target_db_name=Path(target_database_name or tgt_cfg.database).name
                    if tgt_cfg.db_type == "sqlite" and (target_database_name or tgt_cfg.database)
                    else (target_database_name or tgt_cfg.database or "")[:128],
                    same_server=bool(same_server),
                    status=status,
                    total_tables=total_t,
                    correct_tables=correct_t,
                    partial_tables=partial_t,
                    failed_tables=failed_t,
                    rows_processed=int(rows_processed or 0),
                    started_at=started_dt,
                    finished_at=finished_dt,
                    duration_ms=int(duration_ms),
                    table_results=safe_tables,
                )
            )
            db.commit()
    except Exception as exc:
        logger.warning("Failed saving platform MigrationHistory row: %s", type(exc).__name__)


def _run_migration_job(
    job_id: str,
    source_cfg: ConnectionConfig,
    target_cfg: ConnectionConfig,
    selected_tables: list[str] | None,
    batch_size: int,
    retry_failed_only: bool,
    existing_table_policy: str = "replace",
    target_database_name: str | None = None,
    database_created: bool = False,
    same_server: bool = False,
    effective_mode: str = "mode1",
    started_at: str | None = None,
    owner_user_id: str | None = None,
    client_ip: str | None = None,
) -> None:
    run_started_dt = datetime.now(timezone.utc)
    run_started_iso = started_at or run_started_dt.isoformat()
    run_start_mono = time.perf_counter()
    job_secrets = (source_cfg.password, target_cfg.password, source_cfg.user, target_cfg.user)

    if effective_mode != "mode3":
        log_activity(
            user_id=owner_user_id,
            event_type="MIGRATION_STARTED",
            action_description=(
                f"Started {'retry ' if retry_failed_only else ''}migration "
                f"({source_cfg.db_type} -> {target_cfg.db_type})"
            ),
            status="STARTED",
            source_db_type=source_cfg.db_type,
            target_db_type=target_cfg.db_type,
            started_at=run_started_dt,
            tables_processed=len(selected_tables) if selected_tables else None,
            details={"mode": effective_mode, "retry_failed_only": bool(retry_failed_only)},
            ip_address=client_ip,
            explicit_secrets=job_secrets,
        )

    def _on_progress(done: int, total: int, tbl: str, state: str) -> None:
        pct = int((done / max(total, 1)) * 75) if total > 0 else 0
        _update_job(
            job_id,
            migrate_step="migrating",
            tables_done=done,
            total_tables=total,
            current_table=tbl,
            current_state=state,
            percent=pct,
            message=f"Migrating: {tbl} ({done}/{total})",
        )

    try:
        with get_adapter(source_cfg) as src, get_adapter(target_cfg) as tgt:
            policy = (existing_table_policy or "replace").strip().lower()
            requested_tables = selected_tables if selected_tables else None
            tables_to_migrate = requested_tables
            val_tables_override: list[str] | None = None

            if not retry_failed_only and policy == "skip":
                all_source = requested_tables or src.list_tables()
                existing_tgt_lower = {t.lower() for t in tgt.list_tables()}
                tables_to_migrate = [t for t in all_source if t.lower() not in existing_tgt_lower]
                val_tables_override = list(all_source)

            if not retry_failed_only and policy == "skip" and tables_to_migrate == []:
                mig_results = []
            else:
                engine = MigrationEngine(src, tgt, batch_size=batch_size)
                mig_results = engine.migrate(
                    selected_tables=tables_to_migrate,
                    retry_failed_only=retry_failed_only,
                    progress_callback=_on_progress,
                )

            if retry_failed_only and not mig_results:
                _update_job(
                    job_id,
                    status="completed",
                    migrate_step="done",
                    tables_done=0,
                    total_tables=0,
                    current_table="",
                    current_state="DONE",
                    percent=100,
                    message="No failed tables found to retry.",
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
                return

            _update_job(
                job_id,
                status="validating",
                migrate_step="validating",
                current_state="VALIDATING",
                percent=82,
                message="Validating migrated tables...",
            )

            validator = MigrationValidator(src, tgt)
            if val_tables_override is not None:
                val_tables = val_tables_override
            elif mig_results:
                val_tables = [r.table_name for r in mig_results]
            else:
                val_tables = selected_tables if selected_tables else None
            val_results = _normalize_validation_results(validator.validate_all(val_tables))
            extra_tables = _compute_extra_target_tables(src, tgt)

        completed_dt = datetime.now(timezone.utc)
        now_iso = completed_dt.isoformat()
        duration_sec = round(max(time.perf_counter() - run_start_mono, 0.0), 3)
        duration_ms = int(round(duration_sec * 1000))
        with STATE.lock:
            if retry_failed_only and STATE.validation_results:
                merged_mig = _merge_by_table(STATE.migration_results, mig_results)
                merged_val = _merge_by_table(STATE.validation_results, val_results)
                STATE.migration_results = merged_mig
                STATE.validation_results = merged_val
            else:
                merged_mig = mig_results
                merged_val = val_results
                STATE.migration_results = mig_results
                STATE.validation_results = val_results
            STATE.last_source = source_cfg
            STATE.last_target = target_cfg
            STATE.generated_at = now_iso
            STATE.is_demo = False
            STATE.run_mode = "migrated_and_validated"
            STATE.run_id = job_id
            STATE.extra_target_tables = extra_tables
            if target_database_name is not None:
                STATE.target_database_name = target_database_name
            if not retry_failed_only:
                STATE.database_created = bool(database_created)
                STATE.created_by_app = bool(database_created)
            STATE.same_server = bool(same_server)
            history_created_flag = STATE.created_by_app
            history_tgt_name = STATE.target_database_name

        if effective_mode != "mode3":
            total_t = len(merged_val)
            correct_t = sum(1 for r in merged_val if r.status == STATUS_CORRECT)
            partial_t = sum(1 for r in merged_val if r.status == STATUS_PARTIAL)
            failed_t = sum(1 for r in merged_val if r.status == STATUS_FAILED)
            rows_proc = (
                sum(int(getattr(r, "rows_written", 0) or 0) for r in merged_mig)
                if merged_mig
                else sum(int(getattr(r, "source_row_count", 0) or 0) for r in merged_val)
            )
            success_pct = round((correct_t / total_t) * 100, 1) if total_t else 0.0
            val_summary = {
                "total_tables": total_t,
                "correct_tables": correct_t,
                "partial_tables": partial_t,
                "failed_tables": failed_t,
                "success_pct": success_pct,
                "extra_target_tables_count": len(extra_tables),
                "rows_processed": rows_proc,
            }
            val_status = "PASSED" if (partial_t == 0 and failed_t == 0) else "MISMATCHES"
            mig_status = (
                "SUCCESS"
                if (partial_t == 0 and failed_t == 0)
                else ("FAILED" if (correct_t == 0 and partial_t == 0 and failed_t > 0) else "PARTIAL")
            )
            err_parts = [
                f"{r.table_name}: {r.error_notes}"
                for r in merged_val
                if r.status != STATUS_CORRECT and getattr(r, "error_notes", "")
            ]
            combined_err = "; ".join(err_parts) if err_parts else None

            log_activity(
                user_id=owner_user_id,
                event_type="VALIDATION_COMPLETED",
                action_description=f"Post-migration validation ({source_cfg.db_type} -> {target_cfg.db_type})",
                status=val_status,
                source_db_type=source_cfg.db_type,
                target_db_type=target_cfg.db_type,
                started_at=run_started_dt,
                completed_at=completed_dt,
                duration_ms=duration_ms,
                tables_processed=total_t,
                rows_processed=rows_proc,
                validation_summary=val_summary,
                error_summary=combined_err,
                details={"mode": effective_mode},
                ip_address=client_ip,
                explicit_secrets=job_secrets,
            )
            log_activity(
                user_id=owner_user_id,
                event_type="MIGRATION_COMPLETED",
                action_description=f"Completed migration ({source_cfg.db_type} -> {target_cfg.db_type})",
                status=mig_status,
                source_db_type=source_cfg.db_type,
                target_db_type=target_cfg.db_type,
                started_at=run_started_dt,
                completed_at=completed_dt,
                duration_ms=duration_ms,
                tables_processed=total_t,
                rows_processed=rows_proc,
                validation_summary=val_summary,
                error_summary=combined_err,
                details={"mode": effective_mode, "retry_failed_only": bool(retry_failed_only)},
                ip_address=client_ip,
                explicit_secrets=job_secrets,
            )
            _record_platform_migration_history(
                owner_user_id=owner_user_id,
                run_id=job_id,
                run_type="RETRY_FAILED" if retry_failed_only else "MIGRATE_AND_VALIDATE",
                effective_mode=effective_mode,
                src_cfg=source_cfg,
                tgt_cfg=target_cfg,
                target_database_name=history_tgt_name,
                same_server=bool(same_server),
                status=mig_status,
                started_dt=run_started_dt,
                finished_dt=completed_dt,
                duration_ms=duration_ms,
                val_results=merged_val,
                rows_processed=rows_proc,
            )

        if effective_mode == "mode1":
            _record_history_run(
                run_id=job_id,
                started_at=run_started_iso,
                ended_at=now_iso,
                duration_seconds=duration_sec,
                run_type="Retry failed" if retry_failed_only else "Migrated and validated",
                src_cfg=source_cfg,
                tgt_cfg=target_cfg,
                target_database_name=history_tgt_name,
                created_by_app=history_created_flag,
                same_server=bool(same_server),
                val_results=merged_val,
                mig_results=merged_mig,
                extra_target_tables=extra_tables,
            )

        _update_job(
            job_id,
            status="completed",
            migrate_step="done",
            current_state="DONE",
            percent=100,
            message="Done — Migration & validation complete!",
            finished_at=now_iso,
        )
    except Exception as exc:
        failed_dt = datetime.now(timezone.utc)
        duration_ms = int(round(max(time.perf_counter() - run_start_mono, 0.0) * 1000))
        safe_err = _sanitize_secret(str(exc), source_cfg.password, target_cfg.password)
        logger.error("Migration job %s failed: %s", job_id, safe_err)
        if effective_mode != "mode3":
            log_activity(
                user_id=owner_user_id,
                event_type="MIGRATION_COMPLETED",
                action_description=f"Migration failed ({source_cfg.db_type} -> {target_cfg.db_type})",
                status="FAILED",
                source_db_type=source_cfg.db_type,
                target_db_type=target_cfg.db_type,
                started_at=run_started_dt,
                completed_at=failed_dt,
                duration_ms=duration_ms,
                tables_processed=len(selected_tables) if selected_tables else 0,
                rows_processed=0,
                error_summary=str(exc),
                details={"mode": effective_mode, "retry_failed_only": bool(retry_failed_only)},
                ip_address=client_ip,
                explicit_secrets=job_secrets,
            )
            _record_platform_migration_history(
                owner_user_id=owner_user_id,
                run_id=job_id,
                run_type="RETRY_FAILED" if retry_failed_only else "MIGRATE_AND_VALIDATE",
                effective_mode=effective_mode,
                src_cfg=source_cfg,
                tgt_cfg=target_cfg,
                target_database_name=locals().get("resolved_tgt_name") or target_database_name,
                same_server=bool(same_server),
                status="FAILED",
                started_dt=run_started_dt,
                finished_dt=failed_dt,
                duration_ms=duration_ms,
                val_results=[],
                rows_processed=0,
            )
        _update_job(
            job_id,
            status="failed",
            current_state="ERROR",
            error=safe_err,
            message=f"Migration failed: {safe_err}",
            finished_at=failed_dt.isoformat(),
        )


def _start_migration_job(
    req: MigrateRequest,
    retry_failed_only: bool,
    background_tasks: BackgroundTasks,
    owner_user_id: str | None = None,
    client_ip: str | None = None,
) -> dict[str, Any]:
    src_cfg, tgt_cfg = _resolve_configs(req.source, req.target)

    database_created = False
    same_server = False
    resolved_tgt_name = (tgt_cfg.database or "").strip()

    if not retry_failed_only:
        src_fp = _get_cached_fingerprint(src_cfg) or fetch_server_fingerprint(src_cfg)
        tgt_fp = _get_cached_fingerprint(tgt_cfg) or fetch_server_fingerprint(tgt_cfg)
        _store_fingerprint(src_cfg, src_fp)
        _store_fingerprint(tgt_cfg, tgt_fp)

        plan = resolve_target_database_plan(
            src_cfg,
            tgt_cfg,
            target_folder=req.target_folder,
            source_fingerprint=src_fp,
            target_fingerprint=tgt_fp,
        )
        same_server = bool(plan.get("same_server"))
        resolved_tgt_name = str(plan.get("target_database_name") or resolved_tgt_name)

        if plan.get("blocked"):
            raise HTTPException(
                status_code=400,
                detail=str(plan.get("block_reason") or "Migration target is blocked."),
            )

        if not plan.get("exists"):
            if req.confirm_create is False:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Database '{resolved_tgt_name}' does not exist on the target server. "
                        "Confirm creation before migrating."
                    ),
                )
            creation = create_empty_target_database(
                tgt_cfg, str(plan.get("resolved_database") or resolved_tgt_name)
            )
            if not creation.get("ok"):
                status_code = 403 if creation.get("status") == "permission_denied" else 400
                raise HTTPException(
                    status_code=status_code,
                    detail=str(creation.get("message") or "Could not create target database."),
                )
            tgt_cfg = creation["config"]
            database_created = bool(creation.get("created"))
            resolved_tgt_name = str(creation.get("database") or resolved_tgt_name)
        else:
            resolved_db = str(plan.get("resolved_database") or resolved_tgt_name)
            tgt_cfg = ConnectionConfig(
                db_type=tgt_cfg.db_type,
                host=tgt_cfg.host,
                port=tgt_cfg.port,
                user=tgt_cfg.user,
                password=tgt_cfg.password,
                database=resolved_db,
                extra=dict(tgt_cfg.extra),
            )
    else:
        src_fp = _get_cached_fingerprint(src_cfg)
        tgt_fp = _get_cached_fingerprint(tgt_cfg)
        same_server = bool(detect_same_server(src_cfg, tgt_cfg, src_fp, tgt_fp)["same_server"])

    effective_mode = _normalize_mode(req.app_mode) if req.app_mode is not None else STATE.current_mode
    started_at_iso = datetime.now(timezone.utc).isoformat()
    job_id = str(uuid.uuid4())
    job_record = {
        "job_id": job_id,
        "owner_user_id": owner_user_id,
        "status": "running",
        "migrate_step": "migrating",
        "retry_failed_only": retry_failed_only,
        "tables_done": 0,
        "total_tables": 0,
        "current_table": "",
        "current_state": "MIGRATING",
        "percent": 0,
        "message": "Migrating tables...",
        "error": None,
        "started_at": started_at_iso,
        "finished_at": None,
        "target_database_name": resolved_tgt_name,
        "database_created": database_created,
        "same_server": same_server,
        "created_by_app": database_created,
    }
    with STATE.lock:
        STATE.last_source = src_cfg
        STATE.last_target = tgt_cfg
        STATE.jobs[job_id] = job_record

    background_tasks.add_task(
        _run_migration_job,
        job_id,
        src_cfg,
        tgt_cfg,
        req.selected_tables,
        req.batch_size,
        retry_failed_only,
        req.existing_table_policy,
        resolved_tgt_name,
        database_created,
        same_server,
        effective_mode,
        started_at_iso,
        owner_user_id,
        client_ip,
    )
    return {
        "job_id": job_id,
        "status": "running",
        "retry_failed_only": retry_failed_only,
        "target_database_name": resolved_tgt_name,
        "database_created": database_created,
        "same_server": same_server,
        "created_by_app": database_created,
    }


def _run_demo_job(job_id: str, size: str = "small") -> None:
    """Run Mode 3 end-to-end demo: create demo_data -> migrate -> validate -> done."""
    demo_dir = Path(DEMO_DIR_NAME)
    size_info = get_demo_size_info(size)
    try:
        _update_job(
            job_id,
            status="running",
            demo_step="creating",
            current_state="CREATING",
            demo_size=size_info["size"],
            planned_rows=size_info["planned_rows"],
            percent=10,
            message=(
                f"Creating {size_info['label']} sample data in demo_data/ "
                f"({size_info['planned_rows']:,} planned rows)..."
            ),
        )
        src_cfg, tgt_cfg, tables = create_demo_databases(demo_dir, size=size_info["size"])

        with STATE.lock:
            STATE.last_source = src_cfg
            STATE.last_target = tgt_cfg

        total = len(tables)
        _update_job(
            job_id,
            demo_step="migrating",
            current_state="MIGRATING",
            total_tables=total,
            tables_done=0,
            percent=20,
            message=f"Migrating {total} sample tables ({size_info['planned_rows']:,} rows)...",
        )

        def _on_demo_progress(done: int, tot: int, tbl: str, state: str) -> None:
            pct = 20 + int((done / max(tot, 1)) * 60)
            _update_job(
                job_id,
                demo_step="migrating",
                tables_done=done,
                total_tables=tot,
                current_table=tbl,
                current_state=state,
                percent=pct,
                message=f"Migrating: {tbl} ({done}/{tot} tables)",
            )

        with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
            engine = MigrationEngine(
                src,
                tgt,
                batch_size=size_info["batch_size"],
                results_path=demo_dir / "demo_migration_results.json",
            )
            mig_start = time.perf_counter()
            mig_results = engine.migrate(progress_callback=_on_demo_progress)
            mig_elapsed = max(time.perf_counter() - mig_start, 0.001)
            migrated_rows = sum(max(int(m.rows_written), 0) for m in mig_results)
            rows_per_sec = round(migrated_rows / mig_elapsed, 1)

            _update_job(
                job_id,
                status="validating",
                demo_step="validating",
                current_state="VALIDATING",
                percent=85,
                message="Checking copied data against source...",
            )

            validator = MigrationValidator(src, tgt)
            val_results = _normalize_validation_results(validator.validate_all())
            extra_tables = _compute_extra_target_tables(src, tgt)

        demo_metrics = {
            "size": size_info["size"],
            "label": size_info["label"],
            "planned_rows": size_info["planned_rows"],
            "migrated_rows": migrated_rows,
            "migration_seconds": round(mig_elapsed, 3),
            "rows_per_second": rows_per_sec,
        }
        now_iso = datetime.now(timezone.utc).isoformat()
        with STATE.lock:
            STATE.migration_results = mig_results
            STATE.validation_results = val_results
            STATE.generated_at = now_iso
            STATE.is_demo = True
            STATE.run_mode = "migrated_and_validated"
            STATE.run_id = job_id
            STATE.extra_target_tables = extra_tables
            STATE.target_database_name = str(tgt_cfg.database)
            STATE.database_created = True
            STATE.created_by_app = True
            STATE.same_server = False
            STATE.demo_metrics = demo_metrics

        _update_job(
            job_id,
            status="completed",
            demo_step="done",
            current_state="DONE",
            percent=100,
            migration_seconds=round(mig_elapsed, 3),
            rows_per_second=rows_per_sec,
            migrated_rows=migrated_rows,
            message="Done! Demo migration & validation complete.",
            finished_at=now_iso,
        )
    except Exception as exc:
        logger.exception("Demo job %s failed", job_id)
        _update_job(
            job_id,
            status="failed",
            demo_step="error",
            current_state="ERROR",
            error=str(exc),
            message=f"Demo failed: {exc}",
            finished_at=datetime.now(timezone.utc).isoformat(),
        )


def _start_demo_job(
    background_tasks: BackgroundTasks, reset: bool = False, size: str = "small"
) -> dict[str, Any]:
    norm_size = normalize_demo_size(size)
    size_info = get_demo_size_info(norm_size)
    with STATE.lock:
        STATE.current_mode = "mode3"
        STATE.demo_metrics = None
        STATE.demo_baseline_summary = None
        STATE.demo_break_changes = []
    if reset:
        reset_demo_directory(Path(DEMO_DIR_NAME))
        with STATE.lock:
            STATE.migration_results = []
            STATE.validation_results = []
            STATE.generated_at = None

    job_id = str(uuid.uuid4())
    with STATE.lock:
        STATE.jobs[job_id] = {
            "job_id": job_id,
            "status": "running",
            "is_demo": True,
            "demo_step": "creating",
            "demo_size": size_info["size"],
            "planned_rows": size_info["planned_rows"],
            "tables_done": 0,
            "total_tables": 0,
            "current_table": "",
            "current_state": "CREATING",
            "percent": 5,
            "message": f"Creating {size_info['label']} sample data ({size_info['planned_rows']:,} planned rows)...",
            "error": None,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
        }

    background_tasks.add_task(_run_demo_job, job_id, norm_size)
    return {
        "job_id": job_id,
        "status": "running",
        "demo_step": "creating",
        "demo_size": size_info["size"],
        "planned_rows": size_info["planned_rows"],
        "reset": reset,
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _serve_spa(request: Request) -> FileResponse:
    settings = get_settings()
    session, _ = resolve_session_and_user(request, settings=settings, slide_expiry=False)
    resp = FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )
    ensure_csrf_token_for_request(request, resp, session, settings)
    return resp


@app.get("/")
@app.get("/login")
@app.get("/register")
@app.get("/forgot-password")
@app.get("/reset-password")
@app.get("/verify-email")
@app.get("/confirm-email-change")
def serve_index(request: Request) -> FileResponse:
    """Serve the single-page HTML dashboard for public landing and auth routes."""
    return _serve_spa(request)


@app.get("/mode1")
@app.get("/mode2")
@app.get("/profile")
def serve_protected_page(request: Request) -> Response:
    """Serve workspace/profile views, redirecting to /login when AUTH_REQUIRED=true and logged out."""
    settings = get_settings()
    if settings.auth_required:
        _, user = resolve_session_and_user(request, settings=settings, slide_expiry=False)
        if user is None:
            return RedirectResponse(url="/login", status_code=302)
    return _serve_spa(request)


@app.get("/dashboard")
def serve_user_dashboard_page(request: Request) -> Response:
    """Serve the User Dashboard, redirecting unauthenticated users to /login."""
    _, user = resolve_session_and_user(request, slide_expiry=False)
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    return _serve_spa(request)


@app.get("/admin")
def serve_admin_page(request: Request) -> Response:
    """Protect admin route: redirect to /login if unauthenticated, 403 if not ADMIN/OWNER."""
    _, user = resolve_session_and_user(request, slide_expiry=False)
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    if user.role not in {ROLE_ADMIN, ROLE_OWNER}:
        raise HTTPException(status_code=403, detail="Administrator privileges required.")
    return _serve_spa(request)


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return app status and platform database connectivity without exposing connection details."""
    return {
        "status": "ok",
        "platform_db": check_platform_db_health(),
    }


@app.get("/api/defaults")
def get_defaults() -> dict[str, Any]:
    """Return supported database types and default ports without any pre-filled demo data."""
    batch_raw = os.getenv("MIGRATION_BATCH_SIZE", "1000")
    batch_size = int(batch_raw) if batch_raw.strip().isdigit() else 1000

    return {
        "supported_databases": get_supported_databases(),
        "default_ports": DEFAULT_PORTS,
        "batch_size": batch_size,
        "source": _empty_connection_dict(),
        "target": _empty_connection_dict(),
        "available_tables": [],
        "demo_sizes": [get_demo_size_info(k) for k in ("small", "medium", "large")],
    }


@app.post("/api/target-plan")
def get_target_plan(req: TargetPlanRequest) -> dict[str, Any]:
    """Resolve optional target DB name, sanitization, same-server detection, and existence."""
    src_cfg = req.source.to_connection_config()
    tgt_cfg = req.target.to_connection_config()
    src_fp = _get_cached_fingerprint(src_cfg)
    if src_fp is None and (src_cfg.host or "").strip():
        src_fp = fetch_server_fingerprint(src_cfg)
        _store_fingerprint(src_cfg, src_fp)
    tgt_fp = _get_cached_fingerprint(tgt_cfg)
    if tgt_fp is None and (tgt_cfg.host or "").strip():
        tgt_fp = fetch_server_fingerprint(tgt_cfg)
        _store_fingerprint(tgt_cfg, tgt_fp)

    return resolve_target_database_plan(
        src_cfg,
        tgt_cfg,
        target_folder=req.target_folder,
        source_fingerprint=src_fp,
        target_fingerprint=tgt_fp,
    )


@app.post("/api/test-connection")
def test_connection(payload: ConnectionPayload, request: Request) -> dict[str, Any]:
    """Test a source or target database connection and list tables if reachable."""
    cfg = payload.to_connection_config()
    _, current_user = resolve_session_and_user(request, slide_expiry=False)
    conn_user_id = current_user.id if current_user is not None else None
    client_ip = extract_client_ip(request)
    conn_started = datetime.now(timezone.utc)
    conn_mono = time.perf_counter()
    conn_role = (payload.role or "source").strip().lower()
    conn_event = (
        "DB_CONNECT_TARGET"
        if conn_role == "target"
        else ("DB_CONNECT_SERVER" if conn_role == "server" else "DB_CONNECT_SOURCE")
    )

    def _record_conn(ok_flag: bool, err_text: str | None = None) -> None:
        finished = datetime.now(timezone.utc)
        dur_ms = int(round(max(time.perf_counter() - conn_mono, 0.0) * 1000))
        src_dialect = cfg.db_type if conn_role != "target" else None
        tgt_dialect = cfg.db_type if conn_role == "target" else None
        log_activity(
            user_id=conn_user_id,
            event_type=conn_event,
            action_description=f"Tested {conn_role} connection ({cfg.db_type or 'unspecified'})",
            status="SUCCESS" if ok_flag else "FAILED",
            source_db_type=src_dialect,
            target_db_type=tgt_dialect,
            started_at=conn_started,
            completed_at=finished,
            duration_ms=dur_ms,
            error_summary=err_text if not ok_flag else None,
            details={"role": conn_role},
            ip_address=client_ip,
            explicit_secrets=(cfg.password, cfg.user),
        )

    if not cfg.db_type:
        _record_conn(False, "No database type selected")
        return {
            "ok": False,
            "message": "Please select a database type.",
            "tables": [],
            "role": payload.role,
        }
    if payload.role == "server":
        if cfg.db_type == "postgres" and not cfg.database:
            cfg.database = "postgres"
        elif cfg.db_type == "mssql" and not cfg.database:
            cfg.database = "master"
        elif cfg.db_type == "sqlite":
            _record_conn(True)
            return {
                "ok": True,
                "message": "SQLite uses local files directly (no server login needed).",
                "tables": [],
                "role": payload.role,
            }

    if cfg.db_type == "sqlite":
        if payload.role == "source" and cfg.database != ":memory:":
            if not cfg.database or not Path(cfg.database).exists():
                msg = f"SQLite source file not found: {cfg.database or '(empty path)'}"
                _record_conn(False, msg)
                return {
                    "ok": False,
                    "message": msg,
                    "tables": [],
                    "role": payload.role,
                }
    elif not cfg.host.strip():
        _record_conn(False, "Host is required.")
        return {
            "ok": False,
            "message": "Host is required.",
            "tables": [],
            "role": payload.role,
        }

    try:
        if payload.role == "target":
            res = test_target_connection_optional_db(cfg, target_folder=payload.target_folder)
            if res.get("fingerprint"):
                _store_fingerprint(cfg, res["fingerprint"])
            peer_plan: dict[str, Any] | None = None
            same_server = False
            resolved_target_name: str | None = (cfg.database or "").strip() or None
            if payload.peer is not None and payload.peer.db_type:
                peer_cfg = payload.peer.to_connection_config()
                peer_fp = _get_cached_fingerprint(peer_cfg) or fetch_server_fingerprint(peer_cfg)
                _store_fingerprint(peer_cfg, peer_fp)
                peer_plan = resolve_target_database_plan(
                    peer_cfg,
                    cfg,
                    target_folder=payload.target_folder,
                    source_fingerprint=peer_fp,
                    target_fingerprint=res.get("fingerprint"),
                )
                same_server = bool(peer_plan.get("same_server"))
                resolved_target_name = str(
                    peer_plan.get("target_database_name") or resolved_target_name or ""
                ) or None
            ok_flag = bool(res.get("ok"))
            clean_msg = _sanitize_secret(str(res.get("message", "")), cfg.password)
            _record_conn(ok_flag, clean_msg if not ok_flag else None)
            return {
                "ok": ok_flag,
                "message": clean_msg,
                "tables": res.get("tables", []),
                "role": payload.role,
                "database_exists": bool(res.get("database_exists")),
                "needs_create_confirmation": bool(res.get("needs_create_confirmation")),
                "target_database_name": resolved_target_name,
                "database_created": False,
                "same_server": same_server,
                "target_plan": peer_plan,
            }

        with get_adapter(cfg) as adapter:
            ok, msg = adapter.test_connection()
            tables: list[str] = []
            if ok:
                try:
                    tables = adapter.list_tables()
                except Exception as exc:
                    logger.warning(
                        "Failed listing tables after connection test: %s",
                        _sanitize_secret(str(exc), cfg.password),
                    )
        fp = fetch_server_fingerprint(cfg) if ok else None
        if fp:
            _store_fingerprint(cfg, fp)

        same_server = False
        if ok and payload.peer is not None and payload.peer.db_type:
            peer_cfg = payload.peer.to_connection_config()
            peer_fp = _get_cached_fingerprint(peer_cfg) or fetch_server_fingerprint(peer_cfg)
            _store_fingerprint(peer_cfg, peer_fp)
            same_server = bool(detect_same_server(cfg, peer_cfg, fp, peer_fp)["same_server"])

        clean_msg = _sanitize_secret(msg, cfg.password)
        _record_conn(bool(ok), clean_msg if not ok else None)
        return {
            "ok": ok,
            "message": clean_msg,
            "tables": tables,
            "role": payload.role,
            "same_server": same_server,
        }
    except Exception as exc:
        safe_err = _sanitize_secret(str(exc), cfg.password)
        logger.warning("Connection test error (%s): %s", cfg.db_type, safe_err)
        _record_conn(False, str(exc))
        return {
            "ok": False,
            "message": safe_err,
            "tables": [],
            "role": payload.role,
        }


@app.post("/api/migrate")
def start_migration(
    req: MigrateRequest, background_tasks: BackgroundTasks, request: Request
) -> dict[str, Any]:
    """Start migration as a background task and return its job_id."""
    _, user = resolve_session_and_user(request, slide_expiry=False)
    return _start_migration_job(
        req,
        retry_failed_only=False,
        background_tasks=background_tasks,
        owner_user_id=str(user.id) if user is not None else None,
        client_ip=extract_client_ip(request),
    )


@app.get("/api/migrate/{job_id}")
def get_migration_progress(job_id: str, request: Request) -> dict[str, Any]:
    """Return live progress for a migration or retry background job (enforcing ownership)."""
    with STATE.lock:
        job = STATE.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
        snapshot = dict(job)

    if not snapshot.get("is_demo") and snapshot.get("owner_user_id"):
        _, user = resolve_session_and_user(request, slide_expiry=False)
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        assert_owns_resource(user, snapshot["owner_user_id"])

    snapshot.pop("owner_user_id", None)
    return snapshot


@app.post("/api/mode")
def set_active_mode(req: ModeSwitchRequest, request: Request) -> dict[str, Any]:
    """Update the active UI mode so Mode 1-only features (History) can be gated."""
    normalized = _normalize_mode(req.mode)
    settings = get_settings()
    if settings.auth_required and normalized in {"mode1", "mode2"}:
        _, user = resolve_session_and_user(request, settings=settings, slide_expiry=False)
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
    with STATE.lock:
        STATE.current_mode = normalized
    return {"mode": normalized}


@app.get("/api/history")
def list_history_runs(
    run_type: str | None = Query(default=None),
    db: str | None = Query(default=None),
    status: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    mode: str | None = Query(default=None),
) -> dict[str, Any]:
    """List Mode 1 migration/validation history runs (newest first)."""
    _require_mode1(mode)
    runs = HISTORY_STORE.list_runs(
        run_type=run_type,
        db_query=db,
        status_filter=status,
        date_from=date_from,
        date_to=date_to,
    )
    return {"runs": runs}


@app.get("/api/history/compare")
def compare_history_runs(
    a: str = Query(...),
    b: str = Query(...),
    mode: str | None = Query(default=None),
) -> dict[str, Any]:
    """Compare two saved Mode 1 runs and return status changes and trend data."""
    _require_mode1(mode)
    try:
        return HISTORY_STORE.compare_runs(a, b)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"History run '{exc.args[0]}' not found.") from exc


@app.get("/api/history/{run_id}")
def get_history_run(run_id: str, mode: str | None = Query(default=None)) -> dict[str, Any]:
    """Return full saved dashboard payload for one Mode 1 history run."""
    _require_mode1(mode)
    entry = HISTORY_STORE.get_run(run_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"History run '{run_id}' not found.")
    tgt_name = entry["target"]["database"]
    created_by_app = bool(entry["target"]["created_by_app"])
    return {
        "has_results": len(entry["results"]) > 0,
        "is_demo": False,
        "is_history_view": True,
        "run_id": entry["run_id"],
        "run_mode": "validated_only" if entry["run_type"] == "Validated only" else "migrated_and_validated",
        "run_label": entry["run_type"],
        "generated_at": entry["ended_at"],
        "started_at": entry["started_at"],
        "ended_at": entry["ended_at"],
        "duration_seconds": entry["duration_seconds"],
        "extra_target_tables": entry["extra_target_tables"],
        "target_database_name": tgt_name,
        "database_created": created_by_app,
        "same_server": entry["same_server"],
        "created_by_app": created_by_app,
        "source": entry["source"],
        "target": entry["target"],
        "app_version": entry["app_version"],
        "summary": entry["summary"],
        "results": entry["results"],
        "manual_check": None,
    }


@app.get("/api/history/{run_id}/report.csv")
def download_history_report_csv(
    run_id: str,
    mode: str | None = Query(default=None),
) -> Response:
    """Download a CSV validation report for a saved Mode 1 history run."""
    _require_mode1(mode)
    entry = HISTORY_STORE.get_run(run_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"History run '{run_id}' not found.")
    payload = {
        "results": entry["results"],
        "target_database_name": entry["target"]["database"],
        "same_server": entry["same_server"],
        "created_by_app": entry["target"]["created_by_app"],
    }
    csv_text = _build_csv_report_text(payload)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="history_{run_id}.csv"'
        },
    )


@app.get("/api/history/{run_id}/report.json")
def download_history_report_json(
    run_id: str,
    mode: str | None = Query(default=None),
) -> JSONResponse:
    """Download a JSON validation report for a saved Mode 1 history run."""
    _require_mode1(mode)
    entry = HISTORY_STORE.get_run(run_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"History run '{run_id}' not found.")
    return JSONResponse(
        content={
            "run_id": entry["run_id"],
            "run_type": entry["run_type"],
            "started_at": entry["started_at"],
            "ended_at": entry["ended_at"],
            "duration_seconds": entry["duration_seconds"],
            "target_database_name": entry["target"]["database"],
            "database_created": bool(entry["target"]["created_by_app"]),
            "same_server": bool(entry["same_server"]),
            "created_by_app": bool(entry["target"]["created_by_app"]),
            "app_version": entry["app_version"],
            "source": entry["source"],
            "target": entry["target"],
            "summary": entry["summary"],
            "results": entry["results"],
        },
        headers={
            "Content-Disposition": f'attachment; filename="history_{run_id}.json"'
        },
    )


@app.delete("/api/history/{run_id}")
def delete_history_run(run_id: str, mode: str | None = Query(default=None)) -> dict[str, Any]:
    """Delete one saved Mode 1 history run."""
    _require_mode1(mode)
    removed = HISTORY_STORE.delete_run(run_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"History run '{run_id}' not found.")
    return {"ok": True, "deleted": run_id}


@app.delete("/api/history")
def clear_all_history(mode: str | None = Query(default=None)) -> dict[str, Any]:
    """Clear all saved Mode 1 history runs."""
    _require_mode1(mode)
    deleted_count = HISTORY_STORE.clear_all()
    return {"ok": True, "deleted_count": deleted_count}


def _execute_readonly_validation(
    src_cfg: ConnectionConfig,
    tgt_cfg: ConnectionConfig,
    selected_tables: list[str] | None,
    sample_size: int = 100,
) -> tuple[list[TableValidationResult], list[str]]:
    """Shared read-only validation runner used by both Mode 1/2 and Mode 3 demo."""
    for label, cfg in (("source", src_cfg), ("target", tgt_cfg)):
        if cfg.db_type == "sqlite" and cfg.database != ":memory:":
            if not cfg.database or not Path(cfg.database).exists():
                raise HTTPException(
                    status_code=400,
                    detail=f"SQLite {label} file not found: {cfg.database or '(empty path)'}",
                )

    try:
        with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
            validator = MigrationValidator(src, tgt, sample_size=sample_size)
            val_results = _normalize_validation_results(
                validator.validate_all(selected_tables if selected_tables else None)
            )
            extra_tables = _compute_extra_target_tables(src, tgt)
            return val_results, extra_tables
    except Exception as exc:
        safe_err = _sanitize_secret(str(exc), src_cfg.password, tgt_cfg.password)
        logger.error("Validation run failed: %s", safe_err)
        raise HTTPException(status_code=400, detail=f"Validation failed: {safe_err}") from exc


@app.post("/api/validate")
def run_validation(req: ValidateRequest, request: Request) -> dict[str, Any]:
    """Read-only validation: compare existing source and target tables without writing."""
    started_dt = datetime.now(timezone.utc)
    started_at_iso = started_dt.isoformat()
    start_mono = time.perf_counter()
    _, current_user = resolve_session_and_user(request, slide_expiry=False)
    val_user_id = current_user.id if current_user is not None else None
    client_ip = extract_client_ip(request)
    effective_mode = _normalize_mode(req.app_mode) if req.app_mode is not None else STATE.current_mode
    src_cfg, tgt_cfg = _resolve_configs(req.source, req.target)
    val_secrets = (src_cfg.password, tgt_cfg.password, src_cfg.user, tgt_cfg.user)

    if effective_mode != "mode3":
        log_activity(
            user_id=val_user_id,
            event_type="VALIDATION_STARTED",
            action_description=f"Started read-only validation ({src_cfg.db_type} -> {tgt_cfg.db_type})",
            status="STARTED",
            source_db_type=src_cfg.db_type,
            target_db_type=tgt_cfg.db_type,
            started_at=started_dt,
            tables_processed=len(req.selected_tables) if req.selected_tables else None,
            details={"mode": effective_mode},
            ip_address=client_ip,
            explicit_secrets=val_secrets,
        )

    try:
        src_fp = _get_cached_fingerprint(src_cfg) or fetch_server_fingerprint(src_cfg)
        tgt_fp = _get_cached_fingerprint(tgt_cfg) or fetch_server_fingerprint(tgt_cfg)
        same_server = bool(detect_same_server(src_cfg, tgt_cfg, src_fp, tgt_fp)["same_server"])
        if not (tgt_cfg.database or "").strip():
            plan = resolve_target_database_plan(
                src_cfg,
                tgt_cfg,
                source_fingerprint=src_fp,
                target_fingerprint=tgt_fp,
            )
            same_server = bool(plan.get("same_server"))
            if not plan.get("exists"):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Target database '{plan.get('target_database_name')}' does not exist "
                        "(Validate only never creates databases)."
                    ),
                )
            tgt_cfg = ConnectionConfig(
                db_type=tgt_cfg.db_type,
                host=tgt_cfg.host,
                port=tgt_cfg.port,
                user=tgt_cfg.user,
                password=tgt_cfg.password,
                database=str(plan.get("resolved_database") or ""),
                extra=dict(tgt_cfg.extra),
            )

        val_results, extra_tables = _execute_readonly_validation(
            src_cfg,
            tgt_cfg,
            req.selected_tables if req.selected_tables else None,
            sample_size=req.sample_size,
        )
    except HTTPException as http_exc:
        if effective_mode != "mode3":
            failed_dt = datetime.now(timezone.utc)
            dur_ms = int(round(max(time.perf_counter() - start_mono, 0.0) * 1000))
            log_activity(
                user_id=val_user_id,
                event_type="VALIDATION_COMPLETED",
                action_description=f"Validation failed ({src_cfg.db_type} -> {tgt_cfg.db_type})",
                status="FAILED",
                source_db_type=src_cfg.db_type,
                target_db_type=tgt_cfg.db_type,
                started_at=started_dt,
                completed_at=failed_dt,
                duration_ms=dur_ms,
                error_summary=str(http_exc.detail),
                details={"mode": effective_mode},
                ip_address=client_ip,
                explicit_secrets=val_secrets,
            )
        raise
    except Exception as exc:
        if effective_mode != "mode3":
            failed_dt = datetime.now(timezone.utc)
            dur_ms = int(round(max(time.perf_counter() - start_mono, 0.0) * 1000))
            log_activity(
                user_id=val_user_id,
                event_type="VALIDATION_COMPLETED",
                action_description=f"Validation failed ({src_cfg.db_type} -> {tgt_cfg.db_type})",
                status="FAILED",
                source_db_type=src_cfg.db_type,
                target_db_type=tgt_cfg.db_type,
                started_at=started_dt,
                completed_at=failed_dt,
                duration_ms=dur_ms,
                error_summary=str(exc),
                details={"mode": effective_mode},
                ip_address=client_ip,
                explicit_secrets=val_secrets,
            )
        raise HTTPException(
            status_code=400,
            detail=f"Validation failed: {_sanitize_secret(str(exc), src_cfg.password, tgt_cfg.password)}",
        ) from exc

    completed_dt = datetime.now(timezone.utc)
    now_iso = completed_dt.isoformat()
    duration_sec = round(max(time.perf_counter() - start_mono, 0.0), 3)
    duration_ms = int(round(duration_sec * 1000))

    if effective_mode != "mode3":
        total_t = len(val_results)
        correct_t = sum(1 for r in val_results if r.status == STATUS_CORRECT)
        partial_t = sum(1 for r in val_results if r.status == STATUS_PARTIAL)
        failed_t = sum(1 for r in val_results if r.status == STATUS_FAILED)
        rows_proc = sum(int(getattr(r, "source_row_count", 0) or 0) for r in val_results)
        success_pct = round((correct_t / total_t) * 100, 1) if total_t else 0.0
        val_summary = {
            "total_tables": total_t,
            "correct_tables": correct_t,
            "partial_tables": partial_t,
            "failed_tables": failed_t,
            "success_pct": success_pct,
            "extra_target_tables_count": len(extra_tables),
            "rows_processed": rows_proc,
        }
        val_status = "PASSED" if (partial_t == 0 and failed_t == 0) else "MISMATCHES"
        err_parts = [
            f"{r.table_name}: {r.error_notes}"
            for r in val_results
            if r.status != STATUS_CORRECT and getattr(r, "error_notes", "")
        ]
        log_activity(
            user_id=val_user_id,
            event_type="VALIDATION_COMPLETED",
            action_description=f"Read-only validation ({src_cfg.db_type} -> {tgt_cfg.db_type})",
            status=val_status,
            source_db_type=src_cfg.db_type,
            target_db_type=tgt_cfg.db_type,
            started_at=started_dt,
            completed_at=completed_dt,
            duration_ms=duration_ms,
            tables_processed=total_t,
            rows_processed=rows_proc,
            validation_summary=val_summary,
            error_summary="; ".join(err_parts) if err_parts else None,
            details={"mode": effective_mode},
            ip_address=client_ip,
            explicit_secrets=val_secrets,
        )
    run_id = str(uuid.uuid4())
    resolved_tgt_name = (tgt_cfg.database or "").strip() or None
    with STATE.lock:
        STATE.last_source = src_cfg
        STATE.last_target = tgt_cfg
        STATE.validation_results = val_results
        STATE.migration_results = []
        STATE.generated_at = now_iso
        STATE.is_demo = False
        STATE.run_mode = "validated_only"
        STATE.run_id = run_id
        STATE.extra_target_tables = extra_tables
        STATE.target_database_name = resolved_tgt_name
        STATE.database_created = False
        STATE.created_by_app = False
        STATE.same_server = same_server

    if effective_mode == "mode1":
        _record_history_run(
            run_id=run_id,
            started_at=started_at_iso,
            ended_at=now_iso,
            duration_seconds=duration_sec,
            run_type="Validated only",
            src_cfg=src_cfg,
            tgt_cfg=tgt_cfg,
            target_database_name=resolved_tgt_name,
            created_by_app=False,
            same_server=same_server,
            val_results=val_results,
            mig_results=[],
            extra_target_tables=extra_tables,
        )

    return _build_results_payload(
        val_results,
        [],
        now_iso,
        is_demo=False,
        src_cfg=src_cfg,
        tgt_cfg=tgt_cfg,
        run_mode="validated_only",
        run_id=run_id,
        extra_target_tables=extra_tables,
        target_database_name=resolved_tgt_name,
        database_created=False,
        same_server=same_server,
        created_by_app=False,
    )


@app.post("/api/demo/start")
def start_demo(
    background_tasks: BackgroundTasks,
    req: DemoStartRequest | None = Body(default=None),
) -> dict[str, Any]:
    """Run Mode 3 one-click demo: seed demo_data/, migrate, and validate."""
    size = req.size if req is not None else "small"
    return _start_demo_job(background_tasks, reset=False, size=size)


@app.post("/api/demo/reset")
def reset_demo() -> dict[str, Any]:
    """Delete demo_data/ SQLite files and clear demo results."""
    reset_demo_directory(Path(DEMO_DIR_NAME))
    with STATE.lock:
        STATE.migration_results = []
        STATE.validation_results = []
        STATE.generated_at = None
        STATE.is_demo = False
        STATE.run_mode = None
        STATE.run_id = None
        STATE.extra_target_tables = []
        STATE.demo_metrics = None
        STATE.demo_baseline_summary = None
        STATE.demo_break_changes = []
        STATE.last_source = None
        STATE.last_target = None
        STATE.target_database_name = None
        STATE.database_created = False
        STATE.created_by_app = False
        STATE.same_server = False
        STATE.current_mode = "landing"
    return {
        "ok": True,
        "cleared": True,
        "message": "Deleted demo_data/ SQLite files and cleared demo results.",
    }


@app.post("/api/demo/break")
def break_demo_data() -> dict[str, Any]:
    """Modify ONLY demo_data/demo_target.db so 'Validate only' catches differences."""
    demo_dir = Path(DEMO_DIR_NAME)
    try:
        res = break_demo_target_database(demo_dir)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with STATE.lock:
        STATE.current_mode = "mode3"
        if STATE.demo_baseline_summary is None and STATE.validation_results:
            cur = _build_results_payload(
                list(STATE.validation_results),
                list(STATE.migration_results),
                STATE.generated_at,
                is_demo=True,
            )
            STATE.demo_baseline_summary = dict(cur["summary"])
        STATE.demo_break_changes = list(res.get("changes") or [])
    return res


@app.post("/api/demo/validate")
def validate_demo_only() -> dict[str, Any]:
    """Read-only Validate only for Mode 3 demo (does NOT touch history.db)."""
    demo_dir = Path(DEMO_DIR_NAME)
    src_path = (demo_dir / "demo_source.db").resolve()
    tgt_path = (demo_dir / "demo_target.db").resolve()
    src_cfg = ConnectionConfig(db_type="sqlite", database=str(src_path))
    tgt_cfg = ConnectionConfig(db_type="sqlite", database=str(tgt_path))

    val_results, extra_tables = _execute_readonly_validation(src_cfg, tgt_cfg, None, sample_size=100)
    now_iso = datetime.now(timezone.utc).isoformat()
    run_id = str(uuid.uuid4())
    with STATE.lock:
        STATE.current_mode = "mode3"
        STATE.last_source = src_cfg
        STATE.last_target = tgt_cfg
        STATE.validation_results = val_results
        STATE.generated_at = now_iso
        STATE.is_demo = True
        STATE.run_mode = "validated_only"
        STATE.run_id = run_id
        STATE.extra_target_tables = extra_tables
        STATE.target_database_name = str(tgt_cfg.database)
        STATE.database_created = True
        STATE.created_by_app = True
        STATE.same_server = False
        baseline = dict(STATE.demo_baseline_summary) if STATE.demo_baseline_summary else None
        changes = list(STATE.demo_break_changes)
        demo_metrics = dict(STATE.demo_metrics) if STATE.demo_metrics else None

    return _build_results_payload(
        val_results,
        [],
        now_iso,
        is_demo=True,
        src_cfg=src_cfg,
        tgt_cfg=tgt_cfg,
        run_mode="validated_only",
        run_id=run_id,
        extra_target_tables=extra_tables,
        target_database_name=str(tgt_cfg.database),
        database_created=True,
        same_server=False,
        created_by_app=True,
        demo_metrics=demo_metrics,
        demo_baseline_summary=baseline,
        demo_break_changes=changes,
    )


@app.post("/api/retry-failed")
def retry_failed(
    req: MigrateRequest, background_tasks: BackgroundTasks, request: Request
) -> dict[str, Any]:
    """Re-migrate only tables that failed in the previous migration run."""
    _, user = resolve_session_and_user(request, slide_expiry=False)
    return _start_migration_job(
        req,
        retry_failed_only=True,
        background_tasks=background_tasks,
        owner_user_id=str(user.id) if user is not None else None,
        client_ip=extract_client_ip(request),
    )


@app.get("/api/results")
def get_results() -> dict[str, Any]:
    """Return the latest migration & validation results as JSON."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        mig_results = list(STATE.migration_results)
        generated_at = STATE.generated_at
        is_demo = STATE.is_demo
        src_cfg = STATE.last_source
        tgt_cfg = STATE.last_target
        run_mode = STATE.run_mode
        run_id = STATE.run_id
        extra_tables = list(STATE.extra_target_tables)
        target_db_name = STATE.target_database_name
        database_created = STATE.database_created
        same_server = STATE.same_server
        created_by_app = STATE.created_by_app
        demo_metrics = dict(STATE.demo_metrics) if (is_demo and STATE.demo_metrics) else None
        demo_baseline = (
            dict(STATE.demo_baseline_summary)
            if (is_demo and STATE.demo_baseline_summary)
            else None
        )
        demo_changes = list(STATE.demo_break_changes) if is_demo else []

    return _build_results_payload(
        val_results,
        mig_results,
        generated_at,
        is_demo=is_demo,
        src_cfg=src_cfg,
        tgt_cfg=tgt_cfg,
        run_mode=run_mode,
        run_id=run_id,
        extra_target_tables=extra_tables,
        target_database_name=target_db_name,
        database_created=database_created,
        same_server=same_server,
        created_by_app=created_by_app,
        demo_metrics=demo_metrics,
        demo_baseline_summary=demo_baseline,
        demo_break_changes=demo_changes,
    )


@app.get("/api/manual-check")
def get_manual_check() -> dict[str, Any]:
    """Return manual SQL verification queries and connection details for the latest run."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        src_cfg = STATE.last_source
        tgt_cfg = STATE.last_target

    if src_cfg is None or tgt_cfg is None:
        raise HTTPException(
            status_code=404, detail="No active migration or validation session found."
        )
    tables = [r.table_name for r in val_results]
    return build_manual_check_info(src_cfg, tgt_cfg, tables)


@app.get("/api/verify.sql")
def download_verify_sql() -> Response:
    """Download the manual verification queries as a .sql script."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        src_cfg = STATE.last_source
        tgt_cfg = STATE.last_target

    if src_cfg is None or tgt_cfg is None:
        content = "-- Run a migration or validation first to generate verification queries.\n"
    else:
        info = build_manual_check_info(
            src_cfg, tgt_cfg, [r.table_name for r in val_results]
        )
        content = info["combined_sql"]

    return Response(
        content=content,
        media_type="application/sql; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="verify_migration.sql"'
        },
    )


@app.get("/api/sample-data.sql")
def download_sample_data_sql(dialect: str | None = Query(default=None)) -> Response:
    """Download a portable .sql script of the sample schema and seed data."""
    with STATE.lock:
        src_cfg = STATE.last_source
    target_dialect = dialect or (src_cfg.db_type if src_cfg else "sqlite")
    sql_script = generate_sample_data_sql(target_dialect)
    return Response(
        content=sql_script,
        media_type="application/sql; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="sample_data.sql"'
        },
    )


def _build_csv_report_text(
    payload: dict[str, Any],
    status: list[str] | None = None,
) -> str:
    rows = payload["results"]
    if status:
        allowed = set(status)
        rows = [r for r in rows if r["status"] in allowed or r["status_category"] in allowed]

    tgt_label = payload.get("target_database_name") or ""
    same_srv_label = "yes" if payload.get("same_server") else "no"
    created_label = "yes" if payload.get("created_by_app") else "no"

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Table",
            "Status",
            "Source Rows",
            "Target Rows",
            "Cols (Src/Tgt)",
            "Sample Mismatches",
            "Duration (s)",
            "Error / Notes",
            "Target Database",
            "Same Server",
            "Created By App",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row["table_name"],
                row["status"],
                row["source_rows"],
                row["target_rows"],
                f"{row['source_col_count']}/{row['target_col_count']}",
                f"{row['sample_mismatches']}/{row['sample_checked']}",
                row["duration_seconds"] if row["duration_seconds"] is not None else "",
                row.get("error_notes") or row.get("error_message") or "",
                tgt_label,
                same_srv_label,
                created_label,
            ]
        )
    return buf.getvalue()


@app.get("/api/report.csv")
def download_report_csv(
    status: list[str] | None = Query(default=None),
) -> Response:
    """Download the latest validation results as a CSV file."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        mig_results = list(STATE.migration_results)
        is_demo = STATE.is_demo
        src_cfg = STATE.last_source
        tgt_cfg = STATE.last_target
        target_db_name = STATE.target_database_name
        database_created = STATE.database_created
        same_server = STATE.same_server
        created_by_app = STATE.created_by_app

    payload = _build_results_payload(
        val_results,
        mig_results,
        None,
        is_demo=is_demo,
        src_cfg=src_cfg,
        tgt_cfg=tgt_cfg,
        target_database_name=target_db_name,
        database_created=database_created,
        same_server=same_server,
        created_by_app=created_by_app,
    )
    csv_text = _build_csv_report_text(payload, status)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="migration_validation_report.csv"'
        },
    )


@app.get("/api/report.json")
def download_report_json() -> JSONResponse:
    """Download the latest validation results as a JSON file."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        tgt_cfg = STATE.last_target
        target_db_name = STATE.target_database_name or (tgt_cfg.database if tgt_cfg else None)
        database_created = STATE.database_created
        same_server = STATE.same_server
        created_by_app = STATE.created_by_app
        run_id = STATE.run_id
        run_mode = STATE.run_mode
        generated_at = STATE.generated_at

    return JSONResponse(
        content={
            "run_id": run_id,
            "run_mode": run_mode,
            "generated_at": generated_at,
            "target_database_name": target_db_name,
            "database_created": bool(database_created),
            "same_server": bool(same_server),
            "created_by_app": bool(created_by_app),
            "results": [r.to_dict() for r in val_results],
        },
        headers={
            "Content-Disposition": 'attachment; filename="migration_validation_report.json"'
        },
    )


def _public_demo_db_entry(entry: dict[str, Any], include_tables: bool = False) -> dict[str, Any]:
    cfg: ConnectionConfig = entry["seeded_cfg"]
    server_label = (
        str(Path(cfg.database).resolve())
        if cfg.db_type == "sqlite"
        else f"{cfg.host or 'localhost'}:{cfg.port or DEFAULT_PORTS.get(cfg.db_type, '')}"
    )
    tables: list[dict[str, Any]] = []
    if include_tables:
        try:
            tables = inspect_database_tables(cfg)
        except Exception as exc:
            logger.warning("Failed inspecting demo database %s: %s", entry["database"], exc)
    total_rows = sum((t["row_count"] or 0) for t in tables)
    return {
        "role": entry.get("role", "source"),
        "db_type": entry["db_type"],
        "host": entry["host"],
        "port": entry["port"],
        "server": server_label,
        "database": entry["database"],
        "created_at": entry["created_at"],
        "table_count": len(tables),
        "total_rows": total_rows,
        "tables": tables,
    }


@app.post("/api/mode2/create-sample-db")
def mode2_create_sample_db(req: CreateSampleDbRequest) -> dict[str, Any]:
    """Mode 2: Create a seeded sample source DB or an empty target DB on the user's server."""
    with STATE.lock:
        STATE.current_mode = "mode2"
    role = (req.role or "source").strip().lower()
    if role not in {"source", "target"}:
        role = "source"
    seed_flag = req.seed_data if req.seed_data is not None else (role == "source")
    default_name = DEFAULT_SAMPLE_DB_NAME if role == "source" else DEFAULT_TARGET_DB_NAME
    requested_name = (req.database_name or "").strip() or default_name

    server_cfg = req.server.to_connection_config()
    if not server_cfg.db_type:
        return {
            "ok": False,
            "status": "invalid_request",
            "requires_confirmation": False,
            "database": requested_name,
            "message": "Please select a database type first.",
        }

    result = provision_sample_database(
        server_cfg=server_cfg,
        new_db_name=requested_name,
        replace_existing=req.replace_existing,
        seed_sample_data=seed_flag,
    )

    if not result.get("ok"):
        return {
            "ok": False,
            "role": role,
            "status": result.get("status", "error"),
            "requires_confirmation": bool(result.get("requires_confirmation", False)),
            "database": result.get("database", requested_name),
            "message": _sanitize_secret(
                str(result.get("message", "Could not create database.")),
                server_cfg.password,
            ),
        }

    seeded_cfg: ConnectionConfig = result["seeded_config"]
    now_iso = datetime.now(timezone.utc).isoformat()
    record = {
        "role": role,
        "server_cfg": server_cfg,
        "seeded_cfg": seeded_cfg,
        "db_type": seeded_cfg.db_type,
        "host": seeded_cfg.host,
        "port": seeded_cfg.port,
        "database": seeded_cfg.database,
        "created_at": now_iso,
    }

    with STATE.lock:
        if role == "source":
            STATE.last_source = seeded_cfg
        else:
            STATE.last_target = seeded_cfg
        STATE.created_demo_databases = [
            item
            for item in STATE.created_demo_databases
            if not (
                item["db_type"] == record["db_type"]
                and item["host"] == record["host"]
                and item["port"] == record["port"]
                and item["database"] == record["database"]
            )
        ]
        STATE.created_demo_databases.append(record)
        public_demos = [_public_demo_db_entry(d, include_tables=True) for d in STATE.created_demo_databases]

    return {
        "ok": True,
        "role": role,
        "status": "created",
        "database": result["database"],
        "tables": result["tables"],
        "message": result["message"],
        "connection_config": {
            "db_type": seeded_cfg.db_type,
            "host": seeded_cfg.host,
            "port": seeded_cfg.port,
            "user": seeded_cfg.user,
            "database": seeded_cfg.database,
        },
        "source_config": {
            "db_type": seeded_cfg.db_type,
            "host": seeded_cfg.host,
            "port": seeded_cfg.port,
            "user": seeded_cfg.user,
            "database": seeded_cfg.database,
        }
        if role == "source"
        else None,
        "created_demo_count": len(public_demos),
        "created_demos": public_demos,
    }


@app.get("/api/mode2/demo-databases")
def mode2_list_demo_databases() -> dict[str, Any]:
    """Return Mode 2 demo databases created in this session along with live table row counts."""
    with STATE.lock:
        entries = list(STATE.created_demo_databases)
    demos = [_public_demo_db_entry(d, include_tables=True) for d in entries]
    return {"count": len(demos), "databases": demos}


@app.post("/api/mode2/cleanup")
def mode2_cleanup_demo_databases() -> dict[str, Any]:
    """Remove only the demo databases created by this app during the session."""
    with STATE.lock:
        entries = list(STATE.created_demo_databases)

    if not entries:
        return {
            "ok": True,
            "removed": [],
            "errors": [],
            "remaining_count": 0,
            "message": "No demo databases created by this app to clean up.",
        }

    removed: list[str] = []
    errors: list[str] = []
    remaining: list[dict[str, Any]] = []

    for entry in entries:
        ok, msg = drop_demo_database(entry["server_cfg"], entry["database"])
        if ok:
            removed.append(entry["database"])
        else:
            errors.append(f"{entry['database']}: {msg}")
            remaining.append(entry)

    with STATE.lock:
        STATE.created_demo_databases = remaining
        if not remaining:
            if STATE.last_source and STATE.last_source.database in removed:
                STATE.last_source = None
            if STATE.last_target and STATE.last_target.database in removed:
                STATE.last_target = None

    return {
        "ok": len(errors) == 0,
        "removed": removed,
        "errors": errors,
        "remaining_count": len(remaining),
        "message": (
            f"Cleaned up {len(removed)} demo database(s)."
            if not errors
            else f"Removed {len(removed)}, failed {len(errors)}: {'; '.join(errors)}"
        ),
    }
