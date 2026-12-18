"""Protected user and administrator API endpoints for activity and audit history."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from audit.service import (
    activity_to_dict,
    query_activity_logs,
    query_activity_stats,
    query_admin_overview,
    query_audit_logs,
)
from auth.rbac import (
    assert_owns_resource,
    get_rbac_db,
    require_admin,
    require_authenticated_user,
)
from platform_db.models import ActivityLog, User, UserSession

router = APIRouter(tags=["activity"])


def _parse_optional_iso_dt(raw: str | None, *, end_of_day: bool = False) -> datetime | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
            parsed = datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if end_of_day:
                return parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
            return parsed
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid date filter '{cleaned}'. Use YYYY-MM-DD or ISO-8601.") from exc


def _validate_date_range(date_from: str | None, date_to: str | None) -> tuple[datetime | None, datetime | None]:
    dt_from = _parse_optional_iso_dt(date_from, end_of_day=False)
    dt_to = _parse_optional_iso_dt(date_to, end_of_day=True)
    if dt_from and dt_to and dt_from > dt_to:
        raise HTTPException(status_code=400, detail="date_from cannot be after date_to.")
    return dt_from, dt_to


# ---------------------------------------------------------------------------
# User Activity Endpoints (strictly isolated to authenticated user's own rows)
# ---------------------------------------------------------------------------


_DB_ACTIVITY_TYPES: list[str] = [
    "DB_CONNECT_SOURCE",
    "DB_CONNECT_TARGET",
    "DB_CONNECT_SERVER",
    "MIGRATION_STARTED",
    "MIGRATION_COMPLETED",
    "VALIDATION_STARTED",
    "VALIDATION_COMPLETED",
]


@router.get("/api/user/activity")
def list_user_activity(
    category: str | None = Query(default=None, max_length=24),
    event_type: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None, max_length=32),
    search: str | None = Query(default=None, max_length=120),
    date_from: str | None = Query(default=None, max_length=40),
    date_to: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List only the authenticated user's own paginated activity history."""
    _, current_user = auth_ctx
    norm_category = (category or "").strip().lower()
    if norm_category and norm_category not in {"all", "database"}:
        raise HTTPException(status_code=400, detail="category must be 'database' or 'all'.")
    dt_from, dt_to = _validate_date_range(date_from, date_to)
    return query_activity_logs(
        db,
        user_id=current_user.id,
        event_type=event_type,
        event_types=_DB_ACTIVITY_TYPES if (norm_category == "database" and not event_type) else None,
        status=status,
        search=search,
        date_from=dt_from,
        date_to=dt_to,
        page=page,
        page_size=page_size,
    )


@router.get("/api/user/activity/{activity_id}")
def get_user_activity_item(
    activity_id: uuid.UUID,
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Fetch one activity log item after verifying server-side ownership."""
    _, current_user = auth_ctx
    row = db.get(ActivityLog, activity_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Activity record not found.")
    assert_owns_resource(current_user, row.user_id)
    return {"activity": activity_to_dict(row)}


@router.patch("/api/user/activity/{activity_id}")
@router.put("/api/user/activity/{activity_id}")
@router.delete("/api/user/activity/{activity_id}")
def forbid_user_activity_mutation(
    activity_id: uuid.UUID,
    _auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
) -> None:
    """Explicitly reject attempts to modify or delete immutable activity records."""
    raise HTTPException(status_code=403, detail="Activity logs are immutable and cannot be modified or deleted.")


# ---------------------------------------------------------------------------
# ADMIN & OWNER Platform Monitoring Endpoints
# ---------------------------------------------------------------------------


@router.get("/api/admin/overview")
def admin_overview(
    recent_limit: int = Query(default=10, ge=1, le=50),
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Return real PostgreSQL Admin Dashboard overview statistics and recent platform activity."""
    return query_admin_overview(db, recent_limit=recent_limit)


@router.get("/api/admin/migrations")
def admin_list_migrations(
    user_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None, max_length=32),
    source_db_type: str | None = Query(default=None, max_length=32),
    target_db_type: str | None = Query(default=None, max_length=32),
    search: str | None = Query(default=None, max_length=120),
    date_from: str | None = Query(default=None, max_length=40),
    date_to: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List paginated platform migration runs for monitoring (sanitized, zero credentials)."""
    dt_from, dt_to = _validate_date_range(date_from, date_to)
    return query_activity_logs(
        db,
        user_id=user_id,
        event_types=["MIGRATION_COMPLETED", "MIGRATION_STARTED"],
        status=status,
        source_db_type=source_db_type,
        target_db_type=target_db_type,
        search=search,
        date_from=dt_from,
        date_to=dt_to,
        page=page,
        page_size=page_size,
    )


@router.get("/api/admin/migrations/{activity_id}")
def admin_get_migration_detail(
    activity_id: uuid.UUID,
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Inspect a single sanitized migration record (ADMIN and OWNER only)."""
    row = db.get(ActivityLog, activity_id)
    if row is None or row.event_type not in {"MIGRATION_COMPLETED", "MIGRATION_STARTED"}:
        raise HTTPException(status_code=404, detail="Migration record not found.")
    user = db.get(User, row.user_id) if row.user_id else None
    return {
        "migration": activity_to_dict(
            row,
            user_email=user.email if user else None,
            user_display_name=user.display_name if user else None,
        )
    }


@router.get("/api/admin/activity/stats")
def admin_activity_stats(
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Return platform-wide activity statistics for ADMIN and OWNER."""
    return query_activity_stats(db)


@router.get("/api/admin/activity")
def admin_list_activity(
    user_id: uuid.UUID | None = Query(default=None),
    event_type: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None, max_length=32),
    search: str | None = Query(default=None, max_length=120),
    date_from: str | None = Query(default=None, max_length=40),
    date_to: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List paginated, filterable platform-wide activity history for ADMIN and OWNER."""
    dt_from, dt_to = _validate_date_range(date_from, date_to)
    return query_activity_logs(
        db,
        user_id=user_id,
        event_type=event_type,
        status=status,
        search=search,
        date_from=dt_from,
        date_to=dt_to,
        page=page,
        page_size=page_size,
    )


@router.get("/api/admin/activity/{activity_id}")
def admin_get_activity_item(
    activity_id: uuid.UUID,
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Inspect a single platform activity record (ADMIN and OWNER only)."""
    row = db.get(ActivityLog, activity_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Activity record not found.")
    user = db.get(User, row.user_id) if row.user_id else None
    return {
        "activity": activity_to_dict(
            row,
            user_email=user.email if user else None,
            user_display_name=user.display_name if user else None,
        )
    }


@router.patch("/api/admin/activity/{activity_id}")
@router.put("/api/admin/activity/{activity_id}")
@router.delete("/api/admin/activity/{activity_id}")
def forbid_admin_activity_mutation(
    activity_id: uuid.UUID,
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
) -> None:
    """Reject any attempt (even by ADMIN/OWNER) to modify or delete immutable activity records."""
    raise HTTPException(status_code=403, detail="Activity logs are immutable and cannot be modified or deleted.")


@router.get("/api/admin/audit")
def admin_list_audit_log(
    actor_user_id: uuid.UUID | None = Query(default=None),
    target_user_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None, max_length=64),
    date_from: str | None = Query(default=None, max_length=40),
    date_to: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List paginated append-only administrative AuditLog entries for ADMIN and OWNER."""
    dt_from, dt_to = _validate_date_range(date_from, date_to)
    return query_audit_logs(
        db,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        action=action,
        date_from=dt_from,
        date_to=dt_to,
        page=page,
        page_size=page_size,
    )
