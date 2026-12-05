"""FastAPI backend for the Generic Database Migration Validator."""

from __future__ import annotations

import csv
import io
import logging
import os
import sys
import threading
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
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
from web.sample_data import (  # noqa: E402
    DEMO_DIR_NAME,
    DEMO_FAILED_EXPLANATION,
    create_demo_databases,
    reset_demo_directory,
)

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "postgres": 5432,
    "mssql": 1433,
    "oracle": 1521,
}

app = FastAPI(
    title="Database Migration Validator API",
    description="FastAPI backend for cross-dialect database migration and validation.",
    version="1.0.0",
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Pydantic request/response schemas
# ---------------------------------------------------------------------------


class ConnectionPayload(BaseModel):
    """Database connection parameters submitted by the UI or API client."""

    db_type: str = "sqlite"
    host: str = "localhost"
    port: int | None = None
    user: str = ""
    password: str = ""
    database: str = ""
    role: str | None = None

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


class MigrateRequest(BaseModel):
    """Request body for starting a migration or retry job."""

    source: ConnectionPayload | None = None
    target: ConnectionPayload | None = None
    selected_tables: list[str] | None = None
    batch_size: int = Field(default=1000, ge=50, le=50000)


class ValidateRequest(BaseModel):
    """Request body for running post-migration validation."""

    source: ConnectionPayload | None = None
    target: ConnectionPayload | None = None
    selected_tables: list[str] | None = None
    sample_size: int = Field(default=100, ge=1, le=5000)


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


STATE = _AppState()


def _env_default(prefix: str, field: str, fallback: str = "") -> str:
    return os.getenv(f"{prefix}_{field}", fallback)


def _default_connection_config(prefix: str) -> ConnectionConfig:
    db_type = _env_default(prefix, "DB_TYPE", "sqlite").strip().lower()
    if db_type == "sqlite":
        fallback_db = "./sample_source.db" if prefix == "SOURCE" else "./sample_target.db"
        return ConnectionConfig(
            db_type="sqlite",
            database=_env_default(prefix, "DATABASE", fallback_db),
        )
    port_str = _env_default(prefix, "PORT", str(DEFAULT_PORTS.get(db_type, 0) or ""))
    return ConnectionConfig(
        db_type=db_type,
        host=_env_default(prefix, "HOST", "localhost"),
        port=int(port_str) if port_str.strip().isdigit() else None,
        user=_env_default(prefix, "USER", ""),
        password=_env_default(prefix, "PASSWORD", ""),
        database=_env_default(prefix, "DATABASE", ""),
    )


def _resolve_configs(
    source_payload: ConnectionPayload | None,
    target_payload: ConnectionPayload | None,
) -> tuple[ConnectionConfig, ConnectionConfig]:
    with STATE.lock:
        last_src = STATE.last_source
        last_tgt = STATE.last_target

    src_cfg = (
        source_payload.to_connection_config()
        if source_payload is not None
        else (last_src or _default_connection_config("SOURCE"))
    )
    tgt_cfg = (
        target_payload.to_connection_config()
        if target_payload is not None
        else (last_tgt or _default_connection_config("TARGET"))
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


def _build_results_payload(
    val_results: list[TableValidationResult],
    mig_results: list[TableMigrationResult],
    generated_at: str | None,
    is_demo: bool = False,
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
        item["demo_note"] = (
            DEMO_FAILED_EXPLANATION if (is_demo and cat == "failed") else ""
        )
        rows.append(item)

    return {
        "has_results": total_tables > 0,
        "is_demo": is_demo,
        "generated_at": generated_at,
        "summary": {
            "total_tables": total_tables,
            "transferred_correctly": correct_count,
            "partially_transferred": partial_count,
            "failed": failed_count,
            "success_pct": success_pct,
        },
        "results": rows,
        "migration_results": [asdict(m) for m in mig_results],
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


def _run_migration_job(
    job_id: str,
    source_cfg: ConnectionConfig,
    target_cfg: ConnectionConfig,
    selected_tables: list[str] | None,
    batch_size: int,
    retry_failed_only: bool,
) -> None:
    def _on_progress(done: int, total: int, tbl: str, state: str) -> None:
        pct = int((done / max(total, 1)) * 100) if total > 0 else 0
        _update_job(
            job_id,
            tables_done=done,
            total_tables=total,
            current_table=tbl,
            current_state=state,
            percent=pct,
            message=f"{state}: {tbl} ({done}/{total})",
        )

    try:
        with get_adapter(source_cfg) as src, get_adapter(target_cfg) as tgt:
            engine = MigrationEngine(src, tgt, batch_size=batch_size)
            mig_results = engine.migrate(
                selected_tables=selected_tables if selected_tables else None,
                retry_failed_only=retry_failed_only,
                progress_callback=_on_progress,
            )

            if retry_failed_only and not mig_results:
                _update_job(
                    job_id,
                    status="completed",
                    tables_done=0,
                    total_tables=0,
                    current_table="",
                    current_state="COMPLETED",
                    percent=100,
                    message="No failed tables found to retry.",
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
                return

            _update_job(
                job_id,
                status="validating",
                current_state="VALIDATING",
                message="Running post-migration validation...",
            )

            validator = MigrationValidator(src, tgt)
            val_tables = (
                [r.table_name for r in mig_results]
                if mig_results
                else (selected_tables if selected_tables else None)
            )
            val_results = validator.validate_all(val_tables)

        now_iso = datetime.now(timezone.utc).isoformat()
        with STATE.lock:
            if retry_failed_only and STATE.validation_results:
                STATE.migration_results = _merge_by_table(
                    STATE.migration_results, mig_results
                )
                STATE.validation_results = _merge_by_table(
                    STATE.validation_results, val_results
                )
            else:
                STATE.migration_results = mig_results
                STATE.validation_results = val_results
            STATE.generated_at = now_iso
            STATE.is_demo = False

        _update_job(
            job_id,
            status="completed",
            current_state="COMPLETED",
            percent=100,
            message="Migration & validation complete!",
            finished_at=now_iso,
        )
    except Exception as exc:
        safe_err = _sanitize_secret(str(exc), source_cfg.password, target_cfg.password)
        logger.error("Migration job %s failed: %s", job_id, safe_err)
        _update_job(
            job_id,
            status="failed",
            current_state="ERROR",
            error=safe_err,
            message=f"Migration failed: {safe_err}",
            finished_at=datetime.now(timezone.utc).isoformat(),
        )


def _start_migration_job(
    req: MigrateRequest,
    retry_failed_only: bool,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    src_cfg, tgt_cfg = _resolve_configs(req.source, req.target)
    job_id = str(uuid.uuid4())
    job_record = {
        "job_id": job_id,
        "status": "running",
        "retry_failed_only": retry_failed_only,
        "tables_done": 0,
        "total_tables": 0,
        "current_table": "",
        "current_state": "INITIALIZING",
        "percent": 0,
        "message": "Initializing migration...",
        "error": None,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
    }
    with STATE.lock:
        STATE.jobs[job_id] = job_record

    background_tasks.add_task(
        _run_migration_job,
        job_id,
        src_cfg,
        tgt_cfg,
        req.selected_tables,
        req.batch_size,
        retry_failed_only,
    )
    return {
        "job_id": job_id,
        "status": "running",
        "retry_failed_only": retry_failed_only,
    }


def _run_demo_job(job_id: str) -> None:
    """Run Mode 3 end-to-end demo: create demo_data -> migrate -> validate -> done."""
    demo_dir = Path(DEMO_DIR_NAME)
    try:
        _update_job(
            job_id,
            status="running",
            demo_step="creating",
            current_state="CREATING",
            percent=10,
            message="Creating sample data in demo_data/...",
        )
        src_cfg, tgt_cfg, tables = create_demo_databases(demo_dir)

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
            message=f"Migrating {total} sample tables...",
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
                message=f"Migrating: {tbl} ({done}/{tot})",
            )

        with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
            engine = MigrationEngine(
                src,
                tgt,
                batch_size=500,
                results_path=demo_dir / "demo_migration_results.json",
            )
            mig_results = engine.migrate(progress_callback=_on_demo_progress)

            _update_job(
                job_id,
                status="validating",
                demo_step="validating",
                current_state="VALIDATING",
                percent=85,
                message="Validating migrated tables...",
            )

            validator = MigrationValidator(src, tgt)
            val_results = validator.validate_all()

        now_iso = datetime.now(timezone.utc).isoformat()
        with STATE.lock:
            STATE.migration_results = mig_results
            STATE.validation_results = val_results
            STATE.generated_at = now_iso
            STATE.is_demo = True

        _update_job(
            job_id,
            status="completed",
            demo_step="done",
            current_state="DONE",
            percent=100,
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


def _start_demo_job(background_tasks: BackgroundTasks, reset: bool = False) -> dict[str, Any]:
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
            "tables_done": 0,
            "total_tables": 0,
            "current_table": "",
            "current_state": "CREATING",
            "percent": 5,
            "message": "Creating sample data...",
            "error": None,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
        }

    background_tasks.add_task(_run_demo_job, job_id)
    return {
        "job_id": job_id,
        "status": "running",
        "demo_step": "creating",
        "reset": reset,
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the single-page HTML dashboard."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/defaults")
def get_defaults() -> dict[str, Any]:
    """Return supported database types, default ports, and .env defaults."""
    src = _default_connection_config("SOURCE")
    tgt = _default_connection_config("TARGET")
    batch_raw = os.getenv("MIGRATION_BATCH_SIZE", "1000")
    batch_size = int(batch_raw) if batch_raw.strip().isdigit() else 1000

    tables: list[str] = []
    try:
        should_probe = (
            src.db_type != "sqlite"
            or src.database == ":memory:"
            or (bool(src.database) and Path(src.database).exists())
        )
        if should_probe:
            with get_adapter(src) as adapter:
                ok, _ = adapter.test_connection()
                if ok:
                    tables = adapter.list_tables()
    except Exception:
        tables = []

    src_dict = asdict(src)
    tgt_dict = asdict(tgt)
    src_dict["password"] = ""
    tgt_dict["password"] = ""

    return {
        "supported_databases": get_supported_databases(),
        "default_ports": DEFAULT_PORTS,
        "batch_size": batch_size,
        "source": src_dict,
        "target": tgt_dict,
        "available_tables": tables,
    }


@app.post("/api/test-connection")
def test_connection(payload: ConnectionPayload) -> dict[str, Any]:
    """Test a source or target database connection and list tables if reachable."""
    cfg = payload.to_connection_config()
    if cfg.db_type == "sqlite":
        if payload.role == "source" and cfg.database != ":memory:":
            if not cfg.database or not Path(cfg.database).exists():
                return {
                    "ok": False,
                    "message": f"SQLite source file not found: {cfg.database or '(empty path)'}",
                    "tables": [],
                    "role": payload.role,
                }
    elif not cfg.host.strip():
        return {
            "ok": False,
            "message": "Host is required.",
            "tables": [],
            "role": payload.role,
        }

    try:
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
        return {
            "ok": ok,
            "message": _sanitize_secret(msg, cfg.password),
            "tables": tables,
            "role": payload.role,
        }
    except Exception as exc:
        safe_err = _sanitize_secret(str(exc), cfg.password)
        logger.warning("Connection test error (%s): %s", cfg.db_type, safe_err)
        return {
            "ok": False,
            "message": safe_err,
            "tables": [],
            "role": payload.role,
        }


@app.post("/api/migrate")
def start_migration(
    req: MigrateRequest, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Start migration as a background task and return its job_id."""
    return _start_migration_job(req, retry_failed_only=False, background_tasks=background_tasks)


@app.get("/api/migrate/{job_id}")
def get_migration_progress(job_id: str) -> dict[str, Any]:
    """Return live progress for a migration or retry background job."""
    with STATE.lock:
        job = STATE.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
        return dict(job)


@app.post("/api/validate")
def run_validation(req: ValidateRequest) -> dict[str, Any]:
    """Run post-migration validation and return per-table results."""
    src_cfg, tgt_cfg = _resolve_configs(req.source, req.target)
    try:
        with get_adapter(src_cfg) as src, get_adapter(tgt_cfg) as tgt:
            validator = MigrationValidator(src, tgt, sample_size=req.sample_size)
            val_results = validator.validate_all(
                req.selected_tables if req.selected_tables else None
            )
    except Exception as exc:
        safe_err = _sanitize_secret(str(exc), src_cfg.password, tgt_cfg.password)
        logger.error("Validation run failed: %s", safe_err)
        raise HTTPException(status_code=400, detail=f"Validation failed: {safe_err}") from exc

    now_iso = datetime.now(timezone.utc).isoformat()
    with STATE.lock:
        STATE.validation_results = val_results
        STATE.generated_at = now_iso
        STATE.is_demo = False
        mig_results = list(STATE.migration_results)
        is_demo = STATE.is_demo

    return _build_results_payload(val_results, mig_results, now_iso, is_demo=is_demo)


@app.post("/api/demo/start")
def start_demo(background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Run Mode 3 one-click demo: seed demo_data/, migrate, and validate."""
    return _start_demo_job(background_tasks, reset=False)


@app.post("/api/demo/reset")
def reset_demo(background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Delete and recreate demo_data/ files, then re-run the demo."""
    return _start_demo_job(background_tasks, reset=True)


@app.post("/api/retry-failed")
def retry_failed(
    req: MigrateRequest, background_tasks: BackgroundTasks
) -> dict[str, Any]:
    """Re-migrate only tables that failed in the previous migration run."""
    return _start_migration_job(req, retry_failed_only=True, background_tasks=background_tasks)


@app.get("/api/results")
def get_results() -> dict[str, Any]:
    """Return the latest migration & validation results as JSON."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        mig_results = list(STATE.migration_results)
        generated_at = STATE.generated_at
        is_demo = STATE.is_demo

    return _build_results_payload(val_results, mig_results, generated_at, is_demo=is_demo)


@app.get("/api/report.csv")
def download_report_csv(
    status: list[str] | None = Query(default=None),
) -> Response:
    """Download the latest validation results as a CSV file."""
    with STATE.lock:
        val_results = list(STATE.validation_results)
        mig_results = list(STATE.migration_results)
        is_demo = STATE.is_demo

    payload = _build_results_payload(val_results, mig_results, None, is_demo=is_demo)
    rows = payload["results"]
    if status:
        allowed = set(status)
        rows = [r for r in rows if r["status"] in allowed or r["status_category"] in allowed]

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
                row["error_notes"],
            ]
        )

    return Response(
        content=buf.getvalue(),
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

    return JSONResponse(
        content=[r.to_dict() for r in val_results],
        headers={
            "Content-Disposition": 'attachment; filename="migration_validation_report.json"'
        },
    )
