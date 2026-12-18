"""Role-Based Access Control (RBAC), OWNER_EMAIL synchronization, and ownership isolation."""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Callable, Generator
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from auth.service import resolve_session_and_user
from platform_db.config import PlatformSettings, get_settings
from platform_db.database import get_session_factory
from platform_db.models import User, UserSession

ROLE_USER = "USER"
ROLE_ADMIN = "ADMIN"
ROLE_OWNER = "OWNER"
VALID_ROLES = frozenset({ROLE_USER, ROLE_ADMIN, ROLE_OWNER})


def get_rbac_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a platform DB session for RBAC/protected endpoints."""
    factory = get_session_factory()
    if factory is None:
        raise HTTPException(
            status_code=503,
            detail="Platform PostgreSQL database is not configured.",
        )
    db = factory()
    try:
        yield db
    finally:
        db.close()


def is_designated_owner(user: User, settings: PlatformSettings | None = None) -> bool:
    """Return True if ``user`` holds OWNER role and matches OWNER_EMAIL (when configured)."""
    if user.role != ROLE_OWNER or not user.is_active or user.deleted_at is not None:
        return False
    if user.email_verified_at is None:
        return False
    cfg = settings or get_settings()
    if cfg.owner_email:
        return user.email.strip().lower() == cfg.owner_email
    return True


def sync_owner_role(db: Session, settings: PlatformSettings | None = None) -> dict[str, Any]:
    """Synchronize the OWNER role exclusively to the verified account matching ``OWNER_EMAIL``.

    - If ``OWNER_EMAIL`` is set and a verified, active, non-deleted user with that email exists,
      they are promoted to ``OWNER`` and any other accounts holding ``OWNER`` are demoted to ``USER``.
    - If ``OWNER_EMAIL`` is unset, no account is auto-promoted.
    """
    cfg = settings or get_settings()
    target_email = cfg.owner_email
    if not target_email:
        return {"owner_email_configured": False, "promoted": False, "demoted_count": 0}

    # Demote any stale OWNER accounts whose email does not match OWNER_EMAIL.
    demoted_res = db.execute(
        update(User)
        .where(User.role == ROLE_OWNER, User.email != target_email)
        .values(role=ROLE_USER)
    )
    demoted_count = int(demoted_res.rowcount or 0)

    promoted = False
    candidate = db.execute(select(User).where(User.email == target_email)).scalar_one_or_none()
    if (
        candidate is not None
        and candidate.deleted_at is None
        and candidate.is_active
        and candidate.email_verified_at is not None
        and candidate.role != ROLE_OWNER
    ):
        candidate.role = ROLE_OWNER
        promoted = True

    if promoted or demoted_count:
        db.commit()

    return {
        "owner_email_configured": True,
        "promoted": promoted,
        "demoted_count": demoted_count,
    }


def require_authenticated_user(
    request: Request,
    response: Response,
) -> tuple[UserSession, User]:
    """Require a valid, active, verified authenticated user session (HTTP 401 otherwise)."""
    settings = get_settings()
    session, user = resolve_session_and_user(request, response, settings=settings, slide_expiry=True)
    if session is None or user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return session, user


def require_roles(*allowed_roles: str) -> Callable[..., tuple[UserSession, User]]:
    """Build a reusable FastAPI dependency enforcing server-side RBAC for ``allowed_roles``."""
    allowed = frozenset(allowed_roles)

    def _dependency(
        auth_ctx: tuple[UserSession, User] = Depends(require_authenticated_user),
    ) -> tuple[UserSession, User]:
        session, user = auth_ctx
        settings = get_settings()
        if user.role not in allowed:
            if allowed == {ROLE_OWNER}:
                raise HTTPException(status_code=403, detail="Owner privileges required.")
            raise HTTPException(status_code=403, detail="Administrator privileges required.")

        if user.role == ROLE_OWNER and settings.owner_email:
            if user.email.strip().lower() != settings.owner_email:
                raise HTTPException(status_code=403, detail="Owner privileges required.")
        return session, user

    return _dependency


require_admin = require_roles(ROLE_ADMIN, ROLE_OWNER)
require_owner = require_roles(ROLE_OWNER)


def assert_owns_resource(current_user: User, resource_owner_id: Any) -> None:
    """Enforce server-side ownership isolation so users cannot access another user's records."""
    if resource_owner_id is None or str(current_user.id) != str(resource_owner_id):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access this resource.",
        )


def set_user_role(
    db: Session,
    *,
    actor: User,
    target_user_id: uuid.UUID,
    new_role: str,
    settings: PlatformSettings | None = None,
) -> User:
    """Allow ONLY the designated OWNER to appoint or remove ADMIN privileges on another user."""
    cfg = settings or get_settings()
    if not is_designated_owner(actor, cfg):
        raise HTTPException(status_code=403, detail="Owner privileges required.")

    normalized_role = (new_role or "").strip().upper()
    if normalized_role == ROLE_OWNER:
        raise HTTPException(
            status_code=403,
            detail="OWNER role can only be configured via the OWNER_EMAIL environment variable.",
        )
    if normalized_role not in {ROLE_USER, ROLE_ADMIN}:
        raise HTTPException(status_code=400, detail="Role must be USER or ADMIN.")

    if str(target_user_id) == str(actor.id):
        raise HTTPException(status_code=403, detail="Users cannot modify their own role.")

    target = db.get(User, target_user_id)
    if target is None or target.deleted_at is not None:
        raise HTTPException(status_code=404, detail="User not found.")

    if target.role == ROLE_OWNER:
        raise HTTPException(status_code=403, detail="Cannot modify the OWNER role via API.")

    if normalized_role == ROLE_ADMIN:
        if target.email_verified_at is None:
            raise HTTPException(status_code=400, detail="Cannot appoint an unverified account as ADMIN.")
        if not target.is_active:
            raise HTTPException(status_code=400, detail="Cannot appoint a disabled account as ADMIN.")

    target.role = normalized_role
    db.commit()
    db.refresh(target)
    return target


def set_user_active_status(
    db: Session,
    *,
    actor: User,
    target_user_id: uuid.UUID,
    is_active: bool,
) -> User:
    """Enable or disable a user account with role-hierarchy protections."""
    if actor.role not in {ROLE_ADMIN, ROLE_OWNER}:
        raise HTTPException(status_code=403, detail="Administrator privileges required.")

    if str(target_user_id) == str(actor.id):
        raise HTTPException(status_code=403, detail="You cannot modify your own account status.")

    target = db.get(User, target_user_id)
    if target is None or target.deleted_at is not None:
        raise HTTPException(status_code=404, detail="User not found.")

    if target.role == ROLE_OWNER:
        raise HTTPException(status_code=403, detail="Cannot modify the OWNER account status.")

    if target.role == ROLE_ADMIN and actor.role != ROLE_OWNER:
        raise HTTPException(
            status_code=403,
            detail="Only the OWNER can manage administrator accounts.",
        )

    target.is_active = bool(is_active)
    if not target.is_active:
        db.execute(
            update(UserSession)
            .where(UserSession.user_id == target.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=datetime.now(timezone.utc))
        )

    db.commit()
    db.refresh(target)
    return target


def main(argv: list[str] | None = None) -> int:
    """CLI utility to synchronize OWNER_EMAIL privileges with the platform PostgreSQL database."""
    parser = argparse.ArgumentParser(description="RBAC administration utilities.")
    parser.add_argument("action", choices=["init-owner"], help="Synchronize OWNER_EMAIL role.")
    parser.parse_args(argv)

    factory = get_session_factory()
    if factory is None:
        raise RuntimeError("DATABASE_URL is not configured.")
    with factory() as db:
        result = sync_owner_role(db)
    print(f"Owner sync result: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
