"""RBAC-protected administrative, owner-only, and user-isolated resource routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from audit.service import log_admin_audit
from auth.rbac import (
    ROLE_ADMIN,
    ROLE_OWNER,
    ROLE_USER,
    assert_owns_resource,
    get_rbac_db,
    require_admin,
    require_authenticated_user,
    require_owner,
    set_user_active_status,
    set_user_role,
)
from auth.service import extract_client_ip, user_public_dict
from platform_db.config import get_settings
from platform_db.models import MigrationHistory, User, UserSession

router = APIRouter(tags=["rbac"])


class RoleChangePayload(BaseModel):
    """Request body for OWNER-only role updates."""

    role: str


class UserStatusPayload(BaseModel):
    """Request body for enabling or disabling a user account."""

    is_active: bool


def _admin_user_dict(user: User) -> dict[str, Any]:
    """Safe administrative user view (never exposes password_hash or secrets)."""
    data = user_public_dict(user)
    data["is_active"] = bool(user.is_active)
    data["is_deleted"] = user.deleted_at is not None
    return data


def _migration_history_dict(row: MigrationHistory) -> dict[str, Any]:
    """Sanitized MigrationHistory payload for user-scoped queries."""
    return {
        "id": str(row.id),
        "user_id": str(row.user_id),
        "run_type": row.run_type,
        "mode": row.mode,
        "source_db_type": row.source_db_type,
        "target_db_type": row.target_db_type,
        "source_db_name": row.source_db_name,
        "target_db_name": row.target_db_name,
        "same_server": bool(row.same_server),
        "status": row.status,
        "total_tables": row.total_tables,
        "correct_tables": row.correct_tables,
        "partial_tables": row.partial_tables,
        "failed_tables": row.failed_tables,
        "rows_processed": row.rows_processed,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "duration_ms": row.duration_ms,
        "table_results": list(row.table_results or []),
    }


# ---------------------------------------------------------------------------
# ADMIN + OWNER Routes
# ---------------------------------------------------------------------------


@router.get("/api/admin/users")
def admin_list_users(
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List platform accounts (accessible to ADMIN and OWNER only)."""
    rows = db.execute(select(User).order_by(User.created_at.desc())).scalars().all()
    return {"users": [_admin_user_dict(u) for u in rows]}


@router.get("/api/admin/users/{user_id}")
def admin_get_user(
    user_id: uuid.UUID,
    _auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Get safe profile metadata for a single user (accessible to ADMIN and OWNER only)."""
    user = db.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": _admin_user_dict(user)}


@router.patch("/api/admin/users/{user_id}/status")
def admin_update_user_status(
    user_id: uuid.UUID,
    payload: UserStatusPayload,
    request: Request,
    auth_ctx: tuple[UserSession, User] = Depends(require_admin),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Enable or disable an account (ADMIN can manage USER; OWNER can manage USER and ADMIN)."""
    _, actor = auth_ctx
    updated = set_user_active_status(
        db,
        actor=actor,
        target_user_id=user_id,
        is_active=payload.is_active,
    )
    action_name = "USER_ACTIVATED" if updated.is_active else "USER_DEACTIVATED"
    log_admin_audit(
        db,
        actor_user_id=actor.id,
        action=action_name,
        target_user_id=updated.id,
        action_description=f"{actor.role} set user active status to {updated.is_active}",
        details={"is_active": bool(updated.is_active), "target_role": updated.role},
        ip_address=extract_client_ip(request),
    )
    db.commit()
    return {"ok": True, "user": _admin_user_dict(updated)}


# ---------------------------------------------------------------------------
# OWNER-Only Admin Management Routes
# ---------------------------------------------------------------------------


@router.get("/api/owner/admins")
def owner_list_admins(
    _auth_ctx: tuple[UserSession, User] = Depends(require_owner),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List OWNER and ADMIN accounts (accessible to OWNER only)."""
    rows = (
        db.execute(
            select(User)
            .where(User.role.in_([ROLE_ADMIN, ROLE_OWNER]), User.deleted_at.is_(None))
            .order_by(User.created_at.asc())
        )
        .scalars()
        .all()
    )
    return {"admins": [_admin_user_dict(u) for u in rows]}


@router.patch("/api/owner/users/{user_id}/role")
def owner_set_user_role(
    user_id: uuid.UUID,
    payload: RoleChangePayload,
    request: Request,
    auth_ctx: tuple[UserSession, User] = Depends(require_owner),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Appoint a user as ADMIN or revoke ADMIN back to USER (OWNER only)."""
    _, actor = auth_ctx
    updated = set_user_role(
        db,
        actor=actor,
        target_user_id=user_id,
        new_role=payload.role,
        settings=get_settings(),
    )
    action_name = "APPOINT_ADMIN" if updated.role == ROLE_ADMIN else "REMOVE_ADMIN"
    log_admin_audit(
        db,
        actor_user_id=actor.id,
        action=action_name,
        target_user_id=updated.id,
        action_description=f"OWNER updated user role to {updated.role}",
        details={"new_role": updated.role},
        ip_address=extract_client_ip(request),
    )
    db.commit()
    return {"ok": True, "user": _admin_user_dict(updated)}


@router.post("/api/owner/admins/{user_id}")
def owner_appoint_admin(
    user_id: uuid.UUID,
    request: Request,
    auth_ctx: tuple[UserSession, User] = Depends(require_owner),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Appoint an existing verified user as ADMIN (OWNER only)."""
    _, actor = auth_ctx
    updated = set_user_role(
        db,
        actor=actor,
        target_user_id=user_id,
        new_role=ROLE_ADMIN,
        settings=get_settings(),
    )
    log_admin_audit(
        db,
        actor_user_id=actor.id,
        action="APPOINT_ADMIN",
        target_user_id=updated.id,
        action_description="OWNER appointed user as ADMIN",
        details={"new_role": updated.role},
        ip_address=extract_client_ip(request),
    )
    db.commit()
    return {"ok": True, "user": _admin_user_dict(updated)}


@router.delete("/api/owner/admins/{user_id}")
def owner_remove_admin(
    user_id: uuid.UUID,
    request: Request,
    auth_ctx: tuple[UserSession, User] = Depends(require_owner),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Remove ADMIN privileges from a user, reverting to USER (OWNER only)."""
    _, actor = auth_ctx
    updated = set_user_role(
        db,
        actor=actor,
        target_user_id=user_id,
        new_role=ROLE_USER,
        settings=get_settings(),
    )
    log_admin_audit(
        db,
        actor_user_id=actor.id,
        action="REMOVE_ADMIN",
        target_user_id=updated.id,
        action_description="OWNER removed ADMIN privileges",
        details={"new_role": updated.role},
        ip_address=extract_client_ip(request),
    )
    db.commit()
    return {"ok": True, "user": _admin_user_dict(updated)}


# ---------------------------------------------------------------------------
# User-Isolated Protected Resource Routes
# ---------------------------------------------------------------------------


@router.get("/api/user/migrations")
def list_own_migrations(
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """List only the authenticated user's own migration_history records."""
    _, current_user = auth_ctx
    rows = (
        db.execute(
            select(MigrationHistory)
            .where(MigrationHistory.user_id == current_user.id)
            .order_by(MigrationHistory.started_at.desc())
        )
        .scalars()
        .all()
    )
    return {"migrations": [_migration_history_dict(r) for r in rows]}


@router.get("/api/user/migrations/{migration_id}")
def get_own_migration(
    migration_id: uuid.UUID,
    auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    db: Session = Depends(get_rbac_db),
) -> dict[str, Any]:
    """Fetch one migration_history record, verifying server-side ownership."""
    _, current_user = auth_ctx
    row = db.get(MigrationHistory, migration_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Migration record not found.")
    assert_owns_resource(current_user, row.user_id)
    return {"migration": _migration_history_dict(row)}
