"""Idempotent startup recovery for migration jobs left RUNNING during a server restart."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from audit.sanitizer import sanitize_error_message
from audit.service import log_activity
from platform_db.models import MigrationHistory

logger = logging.getLogger(__name__)

INTERRUPTED_EXPLANATION = "Migration job was interrupted by an unexpected server restart."


def recover_interrupted_jobs(
    db: Session,
    *,
    interrupted_at: datetime | None = None,
    explanation: str = INTERRUPTED_EXPLANATION,
    emit_audit: bool = True,
) -> dict[str, Any]:
    """Mark all MigrationHistory rows stuck in RUNNING state as INTERRUPTED.

    - Leaves SUCCESS, PARTIAL, FAILED, and already-INTERRUPTED rows untouched.
    - Transaction-safe and idempotent: running repeatedly changes zero already-recovered rows.
    """
    now_dt = interrupted_at or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    safe_reason = sanitize_error_message(explanation, max_length=500) or INTERRUPTED_EXPLANATION

    running_rows = list(
        db.execute(select(MigrationHistory).where(MigrationHistory.status == "RUNNING")).scalars().all()
    )
    if not running_rows:
        return {"recovered_count": 0, "job_ids": [], "interrupted_at": now_dt.isoformat()}

    recovered_ids: list[str] = []
    audit_snapshots: list[dict[str, Any]] = []
    for row in running_rows:
        started = getattr(row, "started_at", None)
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        dur_ms = 0
        if started is not None:
            dur_ms = max(int(round((now_dt - started).total_seconds() * 1000)), 0)

        row.status = "INTERRUPTED"
        row.finished_at = now_dt
        if getattr(row, "duration_ms", None) is None:
            row.duration_ms = dur_ms
        row.error_summary = safe_reason
        recovered_ids.append(str(row.id))
        audit_snapshots.append(
            {
                "user_id": row.user_id,
                "source_db_type": row.source_db_type,
                "target_db_type": row.target_db_type,
                "started_at": started,
                "duration_ms": row.duration_ms,
                "tables_processed": int(getattr(row, "total_tables", 0) or 0),
                "rows_processed": int(getattr(row, "rows_processed", 0) or 0),
                "mode": row.mode,
            }
        )

    db.commit()

    if emit_audit:
        for snap in audit_snapshots:
            log_activity(
                user_id=snap["user_id"],
                event_type="MIGRATION_COMPLETED",
                action_description=(
                    f"Migration interrupted on server restart ({snap['source_db_type']} -> {snap['target_db_type']})"
                ),
                status="INTERRUPTED",
                source_db_type=snap["source_db_type"],
                target_db_type=snap["target_db_type"],
                started_at=snap["started_at"],
                completed_at=now_dt,
                duration_ms=snap["duration_ms"],
                tables_processed=snap["tables_processed"],
                rows_processed=snap["rows_processed"],
                error_summary=safe_reason,
                details={"mode": (snap["mode"] or "MODE1").lower(), "interrupted_by_restart": True},
            )

    return {
        "recovered_count": len(recovered_ids),
        "job_ids": recovered_ids,
        "interrupted_at": now_dt.isoformat(),
    }


def recover_interrupted_jobs_on_startup(session_factory: Callable[[], Session] | None) -> dict[str, Any]:
    """Run startup recovery inside an explicit session with rollback safety."""
    if session_factory is None:
        return {"recovered_count": 0, "job_ids": []}
    try:
        with session_factory() as db:
            try:
                return recover_interrupted_jobs(db)
            except Exception:
                db.rollback()
                raise
    except Exception as exc:
        logger.warning("Startup job recovery skipped/failed safely: %s", type(exc).__name__)
        return {"recovered_count": 0, "job_ids": [], "error": type(exc).__name__}
