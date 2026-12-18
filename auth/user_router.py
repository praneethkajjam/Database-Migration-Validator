"""Authenticated, strictly user-isolated routes for the Phase 7 User Dashboard."""

from __future__ import annotations

import math
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from audit.sanitizer import FORBIDDEN_METADATA_KEYS, sanitize_error_message
from audit.service import activity_to_dict, query_activity_logs
from auth.rbac import assert_owns_resource, get_rbac_db, require_authenticated_user
from auth.service import (
    AuthError,
    extract_client_ip,
    request_email_change,
    update_profile_display_name,
    user_public_dict,
)
from platform_db.config import get_settings
from platform_db.models import MigrationHistory, User, UserSession

router = APIRouter(tags=["user-dashboard"])

VALID_MIGRATION_STATUSES: frozenset[str] = frozenset(
    {"SUCCESS", "PARTIAL", "FAILED", "INTERRUPTED", "RUNNING"}
)

PROTECTED_PROFILE_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "role",
        "is_active",
        "email_verified",
        "email_verified_at",
        "deleted_at",
        "password_hash",
        "created_at",
        "updated_at",
        "last_login_at",
    }
)

_DB_OPERATION_EVENT_TYPES: list[str] = [
    "DB_CONNECT_SOURCE",
    "DB_CONNECT_TARGET",
    "DB_CONNECT_SERVER",
    "MIGRATION_STARTED",
    "MIGRATION_COMPLETED",
    "VALIDATION_STARTED",
    "VALIDATION_COMPLETED",
]


class UserProfilePatchPayload(BaseModel):
    """Permitted user profile update fields (rejects protected account attributes)."""

    model_config = ConfigDict(extra="allow")

    display_name: str | None = None
    email: str | None = None
    current_password: str | None = None
    csrf_token: str | None = None


def _sanitize_table_result(entry: Any) -> dict[str, Any]:
    """Strip any forbidden credential/row fields from per-table validation metadata."""
    if not isinstance(entry, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in entry.items():
        kl = str(k).strip().lower()
        if kl in FORBIDDEN_METADATA_KEYS:
            continue
        if isinstance(v, str):
            cleaned[str(k)] = sanitize_error_message(v, max_length=350) or ""
        else:
            cleaned[str(k)] = v
    return cleaned


def _build_validation_details(row: MigrationHistory) -> dict[str, Any]:
    """Build sanitized table-level and aggregate validation details for a MigrationHistory row."""
    raw_tables = list(row.table_results or [])
    tables: list[dict[str, Any]] = []
    for item in raw_tables:
        safe_item = _sanitize_table_result(item)
        if not safe_item:
            continue
        tables.append(
            {
                "table_name": safe_item.get("table_name") or safe_item.get("table") or "unknown",
                "status": safe_item.get("status") or row.status,
                "source_rows": safe_item.get("source_rows")
                if safe_item.get("source_rows") is not None
                else safe_item.get("source_row_count"),
                "target_rows": safe_item.get("target_rows")
                if safe_item.get("target_rows") is not None
                else safe_item.get("target_row_count"),
                "schema_status": safe_item.get("schema_status") or safe_item.get("schema_match"),
                "type_compatibility": safe_item.get("type_compatibility"),
                "mismatch_summary": safe_item.get("mismatch_summary"),
                "error_summary": safe_item.get("error_summary")
                or safe_item.get("error")
                or safe_item.get("error_notes"),
            }
        )

    total = int(row.total_tables or 0)
    correct = int(row.correct_tables or 0)
    partial = int(row.partial_tables or 0)
    failed = int(row.failed_tables or 0)
    success_pct = round((correct / total) * 100, 1) if total > 0 else 0.0

    if row.status in {"RUNNING", "INTERRUPTED"}:
        overall = row.status
    elif failed == 0 and partial == 0 and total > 0 and row.status == "SUCCESS":
        overall = "PASSED"
    elif row.status == "FAILED":
        overall = "FAILED"
    else:
        overall = "MISMATCHES" if (partial > 0 or failed > 0 or row.status == "PARTIAL") else row.status

    return {
        "migration_id": str(row.id),
        "overall_status": overall,
        "total_tables": total,
        "correct_tables": correct,
        "partial_tables": partial,
        "failed_tables": failed,
        "rows_processed": int(row.rows_processed or 0),
        "success_pct": success_pct,
        "tables": tables,
    }


def migration_history_to_dict(row: MigrationHistory, *, include_tables: bool = False) -> dict[str, Any]:
    """Serialize a MigrationHistory row safely (never includes host, port, credentials, or raw rows)."""
    val_details = _build_validation_details(row)
    payload: dict[str, Any] = {
        "id": str(row.id),
        "user_id": str(row.user_id),
        "run_type": row.run_type,
        "mode": row.mode,
        "source_db_type": row.source_db_type,
        "target_db_type": row.target_db_type,
        "source_db_name": row.source_db_name,
        "target_db_name": row.target_db_name,
        "same_server": bool(row.same_server),
        "created_by_app": bool(getattr(row, "created_by_app", False)),
        "status": row.status,
        "validation_status": val_details["overall_status"],
        "total_tables": int(row.total_tables or 0),
        "correct_tables": int(row.correct_tables or 0),
        "partial_tables": int(row.partial_tables or 0),
        "failed_tables": int(row.failed_tables or 0),
        "rows_processed": int(row.rows_processed or 0),
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "duration_ms": row.duration_ms,
        "error_summary": getattr(row, "error_summary", None),
        "extra_target_tables": list(getattr(row, "extra_target_tables", None) or []),
    }
    if include_tables:
        payload["validation_details"] = val_details
        payload["table_results"] = val_details["tables"]
    return payload


def _safe_user_profile_dict(user: User) -> dict[str, Any]:
    data = user_public_dict(user)
    data["is_active"] = bool(user.is_active)
    return data


# ---------------------------------------------------------------------------
# User Dashboard Endpoints (strictly scoped to current_user from session)
# ---------------------------------------------------------------------------


@router.get("/api/user/dashboard")
def get_user_dashboard(
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Return user dashboard summary, recent migrations, and latest DB activities."""
    _, current_user = auth_ctx

    grouped = db.execute(
        select(
            MigrationHistory.status,
            func.count(),
            func.coalesce(func.sum(MigrationHistory.total_tables), 0),
            func.coalesce(func.sum(MigrationHistory.rows_processed), 0),
        )
        .where(MigrationHistory.user_id == current_user.id)
        .group_by(MigrationHistory.status)
    ).all()

    by_status: dict[str, int] = {}
    total_migrations = 0
    total_tables_processed = 0
    total_rows_processed = 0
    for status_val, cnt, tbl_sum, row_sum in grouped:
        key = str(status_val).upper()
        c_int = int(cnt or 0)
        by_status[key] = c_int
        total_migrations += c_int
        total_tables_processed += int(tbl_sum or 0)
        total_rows_processed += int(row_sum or 0)

    recent_migs = (
        db.execute(
            select(MigrationHistory)
            .where(MigrationHistory.user_id == current_user.id)
            .order_by(MigrationHistory.started_at.desc())
            .limit(5)
        )
        .scalars()
        .all()
    )

    recent_act_page = query_activity_logs(
        db,
        user_id=current_user.id,
        event_types=_DB_OPERATION_EVENT_TYPES,
        page=1,
        page_size=8,
    )

    return {
        "profile": _safe_user_profile_dict(current_user),
        "summary": {
            "total_migrations": total_migrations,
            "successful_migrations": by_status.get("SUCCESS", 0),
            "partial_migrations": by_status.get("PARTIAL", 0),
            "failed_migrations": by_status.get("FAILED", 0),
            "running_migrations": by_status.get("RUNNING", 0),
            "interrupted_migrations": by_status.get("INTERRUPTED", 0),
            "total_tables_processed": total_tables_processed,
            "total_rows_processed": total_rows_processed,
        },
        "recent_migrations": [migration_history_to_dict(m) for m in recent_migs],
        "recent_activities": recent_act_page["items"],
    }


@router.get("/api/user/profile")
def get_user_profile(
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
) -> dict[str, Any]:
    """Return authenticated user's own profile details."""
    _, current_user = auth_ctx
    return {"profile": _safe_user_profile_dict(current_user)}


@router.patch("/api/user/profile")
def patch_user_profile(
    payload: UserProfilePatchPayload,
    request: Request,
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Update permitted profile fields for the authenticated user (blocks protected fields)."""
    _, current_user = auth_ctx
    extras = set((payload.model_extra or {}).keys())
    attempted_protected = extras & PROTECTED_PROFILE_FIELDS
    if attempted_protected:
        raise HTTPException(
            status_code=403,
            detail="You cannot modify protected account fields or your own role.",
        )
    unknown_fields = extras - {"new_email"}
    if unknown_fields:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported profile field(s): {', '.join(sorted(unknown_fields))}",
        )

    settings = get_settings()
    ip_addr = extract_client_ip(request)
    email_change_message: str | None = None
    updated_user = current_user

    try:
        if payload.display_name is not None:
            res = update_profile_display_name(
                db,
                user=current_user,
                display_name=payload.display_name,
                ip_address=ip_addr,
                settings=settings,
            )
            updated_dict = res["user"]
        else:
            updated_dict = _safe_user_profile_dict(updated_user)

        requested_email = payload.email or (payload.model_extra or {}).get("new_email")
        if requested_email is not None:
            if not payload.current_password:
                raise HTTPException(
                    status_code=400,
                    detail="Current password is required to change your email address.",
                )
            email_res = request_email_change(
                db,
                user=current_user,
                new_email=str(requested_email),
                current_password=payload.current_password,
                ip_address=ip_addr,
                settings=settings,
            )
            email_change_message = email_res.get("message")

        if payload.display_name is None and requested_email is None:
            raise HTTPException(status_code=400, detail="No permitted profile updates provided.")
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    # Re-read authoritative user snapshot when available
    refreshed = db.get(User, current_user.id)
    profile_data = _safe_user_profile_dict(refreshed) if refreshed is not None else updated_dict
    return {
        "ok": True,
        "profile": profile_data,
        "message": email_change_message or "Profile updated successfully.",
    }


@router.get("/api/user/migrations")
def list_user_migrations(
    status: str | None = Query(default=None, max_length=20),
    search: str | None = Query(default=None, max_length=120),
    sort: str = Query(default="desc", max_length=8),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List paginated, filterable migration history belonging strictly to current_user."""
    _, current_user = auth_ctx

    norm_sort = sort.strip().lower()
    if norm_sort not in {"asc", "desc"}:
        raise HTTPException(status_code=400, detail="sort must be 'asc' or 'desc'.")

    norm_status: str | None = None
    if status and status.strip():
        norm_status = status.strip().upper()
        if norm_status not in VALID_MIGRATION_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid migration status filter: '{status}'.")

    stmt = select(MigrationHistory).where(MigrationHistory.user_id == current_user.id)
    if norm_status:
        stmt = stmt.where(MigrationHistory.status == norm_status)
    if search and search.strip():
        pat = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                MigrationHistory.source_db_type.ilike(pat),
                MigrationHistory.target_db_type.ilike(pat),
                MigrationHistory.source_db_name.ilike(pat),
                MigrationHistory.target_db_name.ilike(pat),
            )
        )

    order_col = (
        MigrationHistory.started_at.asc() if norm_sort == "asc" else MigrationHistory.started_at.desc()
    )
    all_rows = db.execute(stmt.order_by(order_col)).scalars().all()

    # Apply defensive filtering/sorting in Python as well so test DB doubles stay consistent
    filtered = [r for r in all_rows if r.user_id == current_user.id]
    if norm_status:
        filtered = [r for r in filtered if str(r.status).upper() == norm_status]
    if search and search.strip():
        q = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if q in (r.source_db_type or "").lower()
            or q in (r.target_db_type or "").lower()
            or q in (r.source_db_name or "").lower()
            or q in (r.target_db_name or "").lower()
            or q in str(r.id).lower()
        ]
    filtered.sort(key=lambda r: r.started_at or 0, reverse=(norm_sort == "desc"))

    total = len(filtered)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    start = (page - 1) * page_size
    page_rows = filtered[start : start + page_size]

    return {
        "migrations": [migration_history_to_dict(r) for r in page_rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


@router.get("/api/user/migrations/{migration_id}")
def get_user_migration_detail(
    migration_id: uuid.UUID,
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Fetch one migration_history record + sanitized validation details after ownership check."""
    _, current_user = auth_ctx
    row = db.get(MigrationHistory, migration_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Migration record not found.")
    assert_owns_resource(current_user, row.user_id)
    return {"migration": migration_history_to_dict(row, include_tables=True)}


@router.get("/api/user/migrations/{migration_id}/validation")
def get_user_migration_validation(
    migration_id: uuid.UUID,
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Fetch sanitized validation results for one user-owned migration."""
    _, current_user = auth_ctx
    row = db.get(MigrationHistory, migration_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Migration record not found.")
    assert_owns_resource(current_user, row.user_id)
    return {"validation": _build_validation_details(row)}
