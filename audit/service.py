"""Reusable, exception-safe activity tracking and append-only audit service."""

from __future__ import annotations

import logging
import math
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from audit.sanitizer import (
    sanitize_error_message,
    sanitize_metadata,
    sanitize_validation_summary,
)
from auth.security import hash_ip
from platform_db.config import PlatformSettings, get_settings
from platform_db.database import get_session_factory
from platform_db.models import ActivityLog, AuditLog, User

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _coerce_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _clean_dialect(dialect: str | None) -> str | None:
    if not dialect:
        return None
    cleaned = dialect.strip().lower()[:32]
    return cleaned or None


def log_activity(
    db: Session | None = None,
    *,
    user_id: Any | None = None,
    event_type: str,
    action_description: str = "",
    status: str,
    source_db_type: str | None = None,
    target_db_type: str | None = None,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
    duration_ms: int | None = None,
    tables_processed: int | None = None,
    rows_processed: int | None = None,
    validation_summary: dict[str, Any] | None = None,
    error_summary: str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    explicit_secrets: tuple[str | None, ...] = (),
    settings: PlatformSettings | None = None,
) -> uuid.UUID | None:
    """Persist one sanitized ActivityLog entry without ever crashing callers on logging failure."""
    cfg = settings or get_settings()
    norm_user_id = _coerce_uuid(user_id)
    safe_desc = (
        sanitize_error_message(action_description or event_type, *explicit_secrets, max_length=255)
        or event_type[:255]
    )
    safe_err = sanitize_error_message(error_summary, *explicit_secrets, max_length=500)
    safe_details = sanitize_metadata(details or {}, *explicit_secrets)
    if not isinstance(safe_details, dict):
        safe_details = {}
    safe_val_summary = sanitize_validation_summary(validation_summary)

    entry = ActivityLog(
        id=uuid.uuid4(),
        user_id=norm_user_id,
        event_type=str(event_type).strip()[:64],
        action_description=safe_desc,
        source_db_type=_clean_dialect(source_db_type),
        target_db_type=_clean_dialect(target_db_type),
        status=str(status).strip().upper()[:32],
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=int(duration_ms) if duration_ms is not None else None,
        tables_processed=int(tables_processed) if tables_processed is not None else None,
        rows_processed=int(rows_processed) if rows_processed is not None else None,
        validation_summary=safe_val_summary,
        error_summary=safe_err,
        details=safe_details,
        ip_hash=hash_ip(ip_address, cfg.secret_key) if ip_address else None,
    )

    try:
        if db is not None:
            db.add(entry)
            return entry.id

        factory = get_session_factory()
        if factory is None:
            return None
        with factory() as own_db:
            own_db.add(entry)
            own_db.commit()
            return entry.id
    except Exception as exc:
        logger.warning("Failed to record activity event %s: %s", event_type, type(exc).__name__)
        return None


def log_admin_audit(
    db: Session | None = None,
    *,
    actor_user_id: Any,
    action: str,
    target_user_id: Any | None = None,
    action_description: str = "",
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    settings: PlatformSettings | None = None,
) -> uuid.UUID | None:
    """Append an administrative AuditLog row plus matching ActivityLog entry (exception-safe)."""
    cfg = settings or get_settings()
    actor_uuid = _coerce_uuid(actor_user_id)
    target_uuid = _coerce_uuid(target_user_id)
    if actor_uuid is None:
        return None

    safe_details = sanitize_metadata(details or {})
    if not isinstance(safe_details, dict):
        safe_details = {}
    safe_desc = (
        sanitize_error_message(action_description or action, max_length=255) or str(action)[:255]
    )

    audit_entry = AuditLog(
        id=uuid.uuid4(),
        actor_user_id=actor_uuid,
        action=str(action).strip().upper()[:64],
        target_user_id=target_uuid,
        details=safe_details,
    )
    activity_entry = ActivityLog(
        id=uuid.uuid4(),
        user_id=actor_uuid,
        event_type=f"ADMIN_{str(action).strip().upper()}"[:64],
        action_description=safe_desc,
        status="SUCCESS",
        started_at=utcnow(),
        completed_at=utcnow(),
        duration_ms=0,
        details={**safe_details, **({"target_user_id": str(target_uuid)} if target_uuid else {})},
        ip_hash=hash_ip(ip_address, cfg.secret_key) if ip_address else None,
    )

    try:
        if db is not None:
            db.add(audit_entry)
            db.add(activity_entry)
            return audit_entry.id

        factory = get_session_factory()
        if factory is None:
            return None
        with factory() as own_db:
            own_db.add(audit_entry)
            own_db.add(activity_entry)
            own_db.commit()
            return audit_entry.id
    except Exception as exc:
        logger.warning("Failed to record admin audit %s: %s", action, type(exc).__name__)
        return None


def activity_to_dict(
    row: ActivityLog,
    *,
    user_email: str | None = None,
    user_display_name: str | None = None,
) -> dict[str, Any]:
    """Serialize ActivityLog cleanly without exposing raw client IP or sensitive details."""
    return {
        "id": str(row.id),
        "user_id": str(row.user_id) if row.user_id else None,
        "user_email": user_email,
        "user_display_name": user_display_name,
        "event_type": row.event_type,
        "action_description": row.action_description or "",
        "source_db_type": row.source_db_type,
        "target_db_type": row.target_db_type,
        "status": row.status,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "duration_ms": row.duration_ms,
        "tables_processed": row.tables_processed,
        "rows_processed": row.rows_processed,
        "validation_summary": dict(row.validation_summary) if row.validation_summary else None,
        "error_summary": row.error_summary,
        "details": sanitize_metadata(row.details or {}),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def audit_to_dict(row: AuditLog) -> dict[str, Any]:
    """Serialize AuditLog cleanly."""
    return {
        "id": str(row.id),
        "actor_user_id": str(row.actor_user_id),
        "action": row.action,
        "target_user_id": str(row.target_user_id) if row.target_user_id else None,
        "details": sanitize_metadata(row.details or {}),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def query_activity_logs(
    db: Session,
    *,
    user_id: uuid.UUID | None = None,
    event_type: str | None = None,
    event_types: list[str] | None = None,
    status: str | None = None,
    source_db_type: str | None = None,
    target_db_type: str | None = None,
    search: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """Query filtered, paginated ActivityLog rows newest-first with joined user info (zero N+1)."""
    stmt = select(ActivityLog, User.email, User.display_name).outerjoin(User, ActivityLog.user_id == User.id)
    count_stmt = select(func.count()).select_from(ActivityLog).outerjoin(User, ActivityLog.user_id == User.id)

    conditions = []
    if user_id is not None:
        conditions.append(ActivityLog.user_id == user_id)
    if event_type:
        conditions.append(ActivityLog.event_type == event_type.strip().upper())
    elif event_types:
        conditions.append(ActivityLog.event_type.in_([e.strip().upper() for e in event_types]))
    if status:
        conditions.append(ActivityLog.status == status.strip().upper())
    if source_db_type:
        conditions.append(ActivityLog.source_db_type == source_db_type.strip().lower())
    if target_db_type:
        conditions.append(ActivityLog.target_db_type == target_db_type.strip().lower())
    if date_from is not None:
        conditions.append(ActivityLog.created_at >= date_from)
    if date_to is not None:
        conditions.append(ActivityLog.created_at <= date_to)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        conditions.append(
            or_(
                ActivityLog.action_description.ilike(pattern),
                ActivityLog.event_type.ilike(pattern),
                ActivityLog.error_summary.ilike(pattern),
                ActivityLog.source_db_type.ilike(pattern),
                ActivityLog.target_db_type.ilike(pattern),
                User.email.ilike(pattern),
                User.display_name.ilike(pattern),
            )
        )

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(db.execute(count_stmt).scalar() or 0)
    offset = (page - 1) * page_size
    joined_rows = db.execute(
        stmt.order_by(ActivityLog.created_at.desc()).offset(offset).limit(page_size)
    ).all()
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return {
        "items": [
            activity_to_dict(act, user_email=u_email, user_display_name=u_name)
            for act, u_email, u_name in joined_rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def query_admin_overview(db: Session, *, recent_limit: int = 10) -> dict[str, Any]:
    """Compute real PostgreSQL Admin Dashboard overview statistics with aggregate SQL queries."""
    total_users = int(
        db.execute(select(func.count()).select_from(User).where(User.deleted_at.is_(None))).scalar() or 0
    )
    active_users = int(
        db.execute(
            select(func.count())
            .select_from(User)
            .where(User.deleted_at.is_(None), User.is_active.is_(True))
        ).scalar()
        or 0
    )

    mig_rows = db.execute(
        select(ActivityLog.status, func.count())
        .where(ActivityLog.event_type == "MIGRATION_COMPLETED")
        .group_by(ActivityLog.status)
    ).all()
    mig_counts = {str(s).upper(): int(c) for s, c in mig_rows}
    successful_migrations = mig_counts.get("SUCCESS", 0)
    partial_migrations = mig_counts.get("PARTIAL", 0)
    failed_migrations = mig_counts.get("FAILED", 0)
    total_migrations = sum(mig_counts.values())

    total_validations = int(
        db.execute(
            select(func.count())
            .select_from(ActivityLog)
            .where(ActivityLog.event_type == "VALIDATION_COMPLETED")
        ).scalar()
        or 0
    )

    recent_activities = query_activity_logs(db, page=1, page_size=recent_limit)["items"]
    return {
        "total_users": total_users,
        "active_users": active_users,
        "total_migrations": total_migrations,
        "successful_migrations": successful_migrations,
        "partial_migrations": partial_migrations,
        "failed_migrations": failed_migrations,
        "total_validations": total_validations,
        "recent_activities": recent_activities,
    }


def query_activity_stats(db: Session) -> dict[str, Any]:
    """Compute platform-wide activity aggregates for authorized administrators."""
    total_events = int(db.execute(select(func.count()).select_from(ActivityLog)).scalar() or 0)
    audit_events = int(db.execute(select(func.count()).select_from(AuditLog)).scalar() or 0)

    status_rows = db.execute(select(ActivityLog.status, func.count()).group_by(ActivityLog.status)).all()
    by_status = {str(s): int(c) for s, c in status_rows}

    event_rows = db.execute(select(ActivityLog.event_type, func.count()).group_by(ActivityLog.event_type)).all()
    by_event_type = {str(e): int(c) for e, c in event_rows}

    totals_row = db.execute(
        select(
            func.coalesce(func.sum(ActivityLog.tables_processed), 0),
            func.coalesce(func.sum(ActivityLog.rows_processed), 0),
        ).where(ActivityLog.event_type == "MIGRATION_COMPLETED")
    ).one()

    return {
        "total_events": total_events,
        "total_audit_events": audit_events,
        "by_status": by_status,
        "by_event_type": by_event_type,
        "migration_tables_processed": int(totals_row[0] or 0),
        "migration_rows_processed": int(totals_row[1] or 0),
    }


def query_audit_logs(
    db: Session,
    *,
    actor_user_id: uuid.UUID | None = None,
    target_user_id: uuid.UUID | None = None,
    action: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """Query paginated append-only AuditLog records newest-first."""
    stmt = select(AuditLog)
    count_stmt = select(func.count()).select_from(AuditLog)

    conditions = []
    if actor_user_id is not None:
        conditions.append(AuditLog.actor_user_id == actor_user_id)
    if target_user_id is not None:
        conditions.append(AuditLog.target_user_id == target_user_id)
    if action:
        conditions.append(AuditLog.action == action.strip().upper())
    if date_from is not None:
        conditions.append(AuditLog.created_at >= date_from)
    if date_to is not None:
        conditions.append(AuditLog.created_at <= date_to)

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(db.execute(count_stmt).scalar() or 0)
    offset = (page - 1) * page_size
    rows = (
        db.execute(stmt.order_by(AuditLog.created_at.desc()).offset(offset).limit(page_size))
        .scalars()
        .all()
    )
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return {
        "items": [audit_to_dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }
