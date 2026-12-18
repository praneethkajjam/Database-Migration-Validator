"""Core authentication, session, token, profile, and activity logging business logic."""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from auth.email_service import (
    build_account_deleted_notice,
    build_confirm_new_email_message,
    build_email_changed_old_address_notice,
    build_password_changed_notice,
    build_reset_password_message,
    build_verify_email_message,
    get_email_sender,
)
from auth.rate_limit import RATE_LIMITER, RateLimitError
from auth.security import (
    generate_csrf_token,
    generate_token,
    hash_ip,
    hash_password,
    hash_token,
    normalize_email,
    validate_display_name,
    validate_password_policy,
    verify_csrf_token,
    verify_dummy_password,
    verify_password,
)
from platform_db.config import PlatformSettings, get_settings
from platform_db.database import get_session_factory
from platform_db.models import ActivityLog, AuthToken, User, UserSession

SESSION_COOKIE_NAME = "dbm_session"
CSRF_COOKIE_NAME = "dbm_csrf"
EMAIL_VERIFY_TTL_HOURS = 24
EMAIL_CHANGE_TTL_HOURS = 24
PASSWORD_RESET_TTL_HOURS = 1


class AuthError(Exception):
    """Domain error mapped cleanly to a safe HTTP status code and user message."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str | None = None,
        can_resend: bool = False,
        retry_after: int | None = None,
    ) -> None:
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.can_resend = can_resend
        self.retry_after = retry_after
        super().__init__(detail)


def utcnow() -> datetime:
    """Return current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def extract_client_ip(request: Request | None) -> str:
    """Return client IP string best-effort for rate limiting and hashed activity logging."""
    if request is None:
        return "unknown"
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _cookie_secure(settings: PlatformSettings) -> bool:
    return settings.app_env != "local"


def set_session_cookie(response: Response, raw_token: str, settings: PlatformSettings) -> None:
    """Set HttpOnly session cookie with environment-appropriate Secure flag."""
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=settings.session_lifetime_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(settings),
        path="/",
    )


def clear_session_cookie(response: Response, settings: PlatformSettings) -> None:
    """Clear the HttpOnly session cookie."""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(settings),
    )


def set_csrf_cookie(response: Response, csrf_token: str, settings: PlatformSettings) -> None:
    """Set CSRF cookie readable by same-origin scripts and paired with X-CSRF-Token."""
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=settings.session_lifetime_hours * 3600,
        httponly=False,
        samesite="lax",
        secure=_cookie_secure(settings),
        path="/",
    )


def csrf_binding_for_session(session: UserSession | None) -> str:
    """Return HMAC binding string for a logged-in session or anonymous user."""
    if session is not None:
        return f"sess:{session.token_hash}"
    return "anon"


def ensure_csrf_token_for_request(
    request: Request,
    response: Response,
    session: UserSession | None,
    settings: PlatformSettings,
) -> str:
    """Return valid CSRF token for the current session/request and refresh cookie if needed."""
    binding = csrf_binding_for_session(session)
    existing = request.cookies.get(CSRF_COOKIE_NAME)
    if existing and verify_csrf_token(existing, binding, settings.secret_key):
        return existing
    fresh = generate_csrf_token(binding, settings.secret_key)
    set_csrf_cookie(response, fresh, settings)
    return fresh


def validate_csrf_for_request(
    request: Request,
    session: UserSession | None,
    settings: PlatformSettings,
    submitted_field_token: str | None = None,
) -> None:
    """Enforce CSRF token matching cookie and HMAC binding."""
    cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
    header_token = request.headers.get("x-csrf-token") or submitted_field_token
    binding = csrf_binding_for_session(session)

    if not cookie_token or not header_token:
        raise AuthError(403, "Missing CSRF token. Refresh the page and try again.")
    if not hmac.compare_digest(cookie_token, header_token):
        raise AuthError(403, "Invalid CSRF token. Refresh the page and try again.")
    if not verify_csrf_token(header_token, binding, settings.secret_key):
        raise AuthError(403, "Invalid or expired CSRF token. Refresh the page and try again.")


def user_public_dict(user: User) -> dict[str, Any]:
    """Return safe public user profile representation (no password_hash or internal fields)."""
    return {
        "id": str(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "email_verified": user.email_verified_at is not None,
        "email_verified_at": user.email_verified_at.isoformat() if user.email_verified_at else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


_ACTIVITY_DESCRIPTIONS: dict[str, str] = {
    "AUTH_REGISTER": "User registered account",
    "AUTH_REGISTER_DUPLICATE": "Duplicate registration attempt ignored",
    "AUTH_VERIFY_EMAIL": "User verified email address",
    "AUTH_RESEND_VERIFICATION": "Verification email resent",
    "AUTH_LOGIN": "User login attempt",
    "AUTH_LOGOUT": "User logged out",
    "AUTH_LOGOUT_ALL": "User logged out from all sessions",
    "AUTH_PASSWORD_RESET_REQUESTED": "Password reset requested",
    "AUTH_PASSWORD_RESET_COMPLETED": "Password reset completed",
    "PROFILE_DISPLAY_NAME_UPDATED": "Updated profile display name",
    "PROFILE_EMAIL_CHANGE_REQUESTED": "Requested profile email change",
    "PROFILE_EMAIL_CHANGE_COMPLETED": "Completed profile email change",
    "PROFILE_PASSWORD_CHANGED": "Changed account password",
    "ACCOUNT_DELETED": "Deleted and anonymized account",
}


def record_activity(
    db: Session,
    *,
    user_id: Any | None,
    event_type: str,
    status: str,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    settings: PlatformSettings | None = None,
) -> None:
    """Append a sanitized event record into ``activity_logs`` via the centralized logger."""
    from audit.service import log_activity

    now = utcnow()
    desc = _ACTIVITY_DESCRIPTIONS.get(event_type, event_type.replace("_", " ").title())
    log_activity(
        db,
        user_id=user_id,
        event_type=event_type,
        action_description=desc,
        status=status,
        started_at=now,
        completed_at=now,
        duration_ms=0,
        details=details,
        ip_address=ip_address,
        settings=settings,
    )


def _rate_limit_auth_action(
    *,
    bucket: str,
    ip_address: str,
    email_key: str | None = None,
    ip_limit: int = 20,
    email_limit: int = 6,
    window_seconds: int = 900,
) -> None:
    try:
        RATE_LIMITER.check_and_record(f"{bucket}:ip", ip_address, limit=ip_limit, window_seconds=window_seconds)
        if email_key:
            RATE_LIMITER.check_and_record(
                f"{bucket}:email", email_key, limit=email_limit, window_seconds=window_seconds
            )
    except RateLimitError as exc:
        raise AuthError(429, exc.message, retry_after=exc.retry_after_seconds) from exc


def resolve_session_and_user(
    request: Request,
    response: Response | None = None,
    *,
    settings: PlatformSettings | None = None,
    slide_expiry: bool = True,
) -> tuple[UserSession | None, User | None]:
    """Resolve current active verified user from HttpOnly session cookie, updating sliding expiry."""
    cfg = settings or get_settings()
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token:
        return None, None

    factory = get_session_factory()
    if factory is None:
        return None, None

    token_digest = hash_token(raw_token)
    now = utcnow()
    with factory() as db:
        stmt = select(UserSession).where(UserSession.token_hash == token_digest)
        session = db.execute(stmt).scalar_one_or_none()
        if session is None or session.revoked_at is not None:
            return None, None

        expires_at = _as_utc(session.expires_at)
        if expires_at is None or expires_at <= now:
            session.revoked_at = now
            db.commit()
            return None, None

        user = db.get(User, session.user_id)
        if (
            user is None
            or user.deleted_at is not None
            or not user.is_active
            or user.email_verified_at is None
        ):
            return None, None

        if slide_expiry:
            session.last_seen_at = now
            session.expires_at = now + timedelta(hours=cfg.session_lifetime_hours)
            db.commit()
            db.refresh(session)
            db.refresh(user)
            if response is not None:
                set_session_cookie(response, raw_token, cfg)

        db.expunge(session)
        db.expunge(user)
        return session, user


def register_user(
    db: Session,
    *,
    email: str,
    display_name: str,
    password: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Register a new USER account (email_verified_at=None) and email verification link."""
    try:
        norm_email = normalize_email(email)
        clean_name = validate_display_name(display_name)
        validate_password_policy(password, email=norm_email)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    _rate_limit_auth_action(bucket="register", ip_address=ip_address, email_key=norm_email, ip_limit=15, email_limit=5)

    # Ensure an email backend is properly configured (fails clearly in staging/production if unconfigured).
    sender = get_email_sender(settings)

    generic_msg = "If this email can be registered, you will receive a verification message shortly."
    existing = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if existing is not None:
        record_activity(
            db,
            user_id=None,
            event_type="AUTH_REGISTER_DUPLICATE",
            status="IGNORED",
            details={"reason": "duplicate_email"},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()
        return {"ok": True, "message": generic_msg}

    user = User(
        email=norm_email,
        display_name=clean_name,
        password_hash=hash_password(password),
        role="USER",
        email_verified_at=None,
        is_active=True,
    )
    db.add(user)
    db.flush()

    raw_token = generate_token()
    token_row = AuthToken(
        user_id=user.id,
        purpose="EMAIL_VERIFY",
        token_hash=hash_token(raw_token),
        expires_at=utcnow() + timedelta(hours=EMAIL_VERIFY_TTL_HOURS),
    )
    db.add(token_row)

    msg = build_verify_email_message(
        to_email=user.email,
        display_name=user.display_name,
        token=raw_token,
        app_base_url=settings.app_base_url,
    )
    sender.send(msg)

    record_activity(
        db,
        user_id=user.id,
        event_type="AUTH_REGISTER",
        status="SUCCESS",
        details={"role": "USER"},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()
    return {"ok": True, "message": generic_msg}


def verify_email_token(
    db: Session,
    *,
    token: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Consume a 24h single-use verification token and mark user email verified."""
    raw = (token or "").strip()
    if not raw:
        raise AuthError(400, "Verification link is invalid or has expired.")

    tok = db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(raw),
            AuthToken.purpose == "EMAIL_VERIFY",
        )
    ).scalar_one_or_none()

    now = utcnow()
    expires_at = _as_utc(tok.expires_at) if tok else None
    if tok is None or tok.used_at is not None or expires_at is None or expires_at <= now:
        raise AuthError(400, "Verification link is invalid or has expired.")

    user = db.get(User, tok.user_id)
    if user is None or user.deleted_at is not None or not user.is_active:
        raise AuthError(400, "Verification link is invalid or has expired.")

    tok.used_at = now
    if user.email_verified_at is None:
        user.email_verified_at = now

    record_activity(
        db,
        user_id=user.id,
        event_type="AUTH_VERIFY_EMAIL",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()

    from auth.rbac import sync_owner_role

    sync_owner_role(db, settings)
    return {"ok": True, "message": "Your email address has been verified. You can now log in."}


def resend_verification_email(
    db: Session,
    *,
    email: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Issue a new 24h verification email for an unverified active account (generic response)."""
    try:
        norm_email = normalize_email(email)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    _rate_limit_auth_action(bucket="resend_verify", ip_address=ip_address, email_key=norm_email, ip_limit=15, email_limit=5)
    sender = get_email_sender(settings)

    generic_msg = "If this email is registered and unverified, you will receive a verification message shortly."
    user = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if user is not None and user.deleted_at is None and user.is_active and user.email_verified_at is None:
        now = utcnow()
        db.execute(
            update(AuthToken)
            .where(
                AuthToken.user_id == user.id,
                AuthToken.purpose == "EMAIL_VERIFY",
                AuthToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw_token = generate_token()
        db.add(
            AuthToken(
                user_id=user.id,
                purpose="EMAIL_VERIFY",
                token_hash=hash_token(raw_token),
                expires_at=now + timedelta(hours=EMAIL_VERIFY_TTL_HOURS),
            )
        )
        sender.send(
            build_verify_email_message(
                to_email=user.email,
                display_name=user.display_name,
                token=raw_token,
                app_base_url=settings.app_base_url,
            )
        )
        record_activity(
            db,
            user_id=user.id,
            event_type="AUTH_RESEND_VERIFICATION",
            status="SUCCESS",
            details={},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()

    return {"ok": True, "message": generic_msg}


def login_user(
    db: Session,
    *,
    request: Request,
    response: Response,
    email: str,
    password: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Authenticate a verified active user, rotate session token, and set HttpOnly cookie."""
    try:
        norm_email = normalize_email(email)
    except ValueError:
        _rate_limit_auth_action(bucket="login", ip_address=ip_address, email_key=None, ip_limit=25)
        verify_dummy_password(password)
        raise AuthError(401, "Invalid email or password.")

    _rate_limit_auth_action(bucket="login", ip_address=ip_address, email_key=norm_email, ip_limit=25, email_limit=10)
    try:
        RATE_LIMITER.check_login_cooldown(norm_email)
    except RateLimitError as exc:
        raise AuthError(429, exc.message, retry_after=exc.retry_after_seconds) from exc

    user = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if user is None or user.deleted_at is not None:
        verify_dummy_password(password)
        RATE_LIMITER.record_failed_login(norm_email)
        record_activity(
            db,
            user_id=None,
            event_type="AUTH_LOGIN",
            status="FAILED",
            details={"reason": "invalid_credentials"},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()
        raise AuthError(401, "Invalid email or password.")

    if not verify_password(user.password_hash, password):
        RATE_LIMITER.record_failed_login(norm_email)
        record_activity(
            db,
            user_id=user.id,
            event_type="AUTH_LOGIN",
            status="FAILED",
            details={"reason": "invalid_credentials"},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()
        raise AuthError(401, "Invalid email or password.")

    if not user.is_active:
        record_activity(
            db,
            user_id=user.id,
            event_type="AUTH_LOGIN",
            status="FAILED",
            details={"reason": "inactive"},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()
        raise AuthError(403, "This account is currently disabled.")

    if user.email_verified_at is None:
        record_activity(
            db,
            user_id=user.id,
            event_type="AUTH_LOGIN",
            status="UNVERIFIED",
            details={"reason": "email_not_verified"},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()
        raise AuthError(
            403,
            "Please verify your email address before logging in.",
            code="EMAIL_UNVERIFIED",
            can_resend=True,
        )

    RATE_LIMITER.clear_failed_logins(norm_email)
    now = utcnow()

    from auth.rbac import sync_owner_role

    sync_owner_role(db, settings)
    db.refresh(user)

    # Rotate any previous session associated with the cookie on this browser.
    prev_raw = request.cookies.get(SESSION_COOKIE_NAME)
    if prev_raw:
        db.execute(
            update(UserSession)
            .where(UserSession.token_hash == hash_token(prev_raw), UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    raw_session_token = generate_token()
    session_hash = hash_token(raw_session_token)
    ua = (request.headers.get("user-agent") or "")[:250] or None
    session = UserSession(
        user_id=user.id,
        token_hash=session_hash,
        expires_at=now + timedelta(hours=settings.session_lifetime_hours),
        last_seen_at=now,
        user_agent=ua,
    )
    db.add(session)
    user.last_login_at = now

    record_activity(
        db,
        user_id=user.id,
        event_type="AUTH_LOGIN",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()
    db.refresh(user)

    csrf_token = generate_csrf_token(f"sess:{session_hash}", settings.secret_key)
    set_session_cookie(response, raw_session_token, settings)
    set_csrf_cookie(response, csrf_token, settings)
    return {
        "ok": True,
        "user": user_public_dict(user),
        "csrf_token": csrf_token,
    }


def logout_current_session(
    db: Session,
    *,
    session: UserSession | None,
    user: User | None,
    response: Response,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Revoke current server session and clear auth cookie."""
    now = utcnow()
    if session is not None:
        db.execute(
            update(UserSession)
            .where(UserSession.id == session.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    if user is not None:
        record_activity(
            db,
            user_id=user.id,
            event_type="AUTH_LOGOUT",
            status="SUCCESS",
            details={"scope": "current"},
            ip_address=ip_address,
            settings=settings,
        )
    db.commit()

    clear_session_cookie(response, settings)
    anon_csrf = generate_csrf_token("anon", settings.secret_key)
    set_csrf_cookie(response, anon_csrf, settings)
    return {"ok": True, "csrf_token": anon_csrf}


def logout_all_sessions(
    db: Session,
    *,
    user: User,
    response: Response,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Revoke all active sessions for the signed-in user."""
    now = utcnow()
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    record_activity(
        db,
        user_id=user.id,
        event_type="AUTH_LOGOUT_ALL",
        status="SUCCESS",
        details={"scope": "all"},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()

    clear_session_cookie(response, settings)
    anon_csrf = generate_csrf_token("anon", settings.secret_key)
    set_csrf_cookie(response, anon_csrf, settings)
    return {"ok": True, "csrf_token": anon_csrf}


def request_password_reset(
    db: Session,
    *,
    email: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Send 1-hour password reset token if account exists & verified (generic response)."""
    try:
        norm_email = normalize_email(email)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    _rate_limit_auth_action(bucket="forgot_password", ip_address=ip_address, email_key=norm_email, ip_limit=15, email_limit=5)
    sender = get_email_sender(settings)

    generic_msg = "If this email is registered, you will receive password reset instructions shortly."
    user = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if (
        user is not None
        and user.deleted_at is None
        and user.is_active
        and user.email_verified_at is not None
    ):
        now = utcnow()
        db.execute(
            update(AuthToken)
            .where(
                AuthToken.user_id == user.id,
                AuthToken.purpose == "PASSWORD_RESET",
                AuthToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw_token = generate_token()
        db.add(
            AuthToken(
                user_id=user.id,
                purpose="PASSWORD_RESET",
                token_hash=hash_token(raw_token),
                expires_at=now + timedelta(hours=PASSWORD_RESET_TTL_HOURS),
            )
        )
        sender.send(
            build_reset_password_message(
                to_email=user.email,
                display_name=user.display_name,
                token=raw_token,
                app_base_url=settings.app_base_url,
            )
        )
        record_activity(
            db,
            user_id=user.id,
            event_type="AUTH_PASSWORD_RESET_REQUESTED",
            status="SUCCESS",
            details={},
            ip_address=ip_address,
            settings=settings,
        )
        db.commit()

    return {"ok": True, "message": generic_msg}


def complete_password_reset(
    db: Session,
    *,
    token: str,
    new_password: str,
    response: Response,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Verify reset token, update password, revoke ALL sessions, and send notice email."""
    raw = (token or "").strip()
    if not raw:
        raise AuthError(400, "Reset link is invalid or has expired.")

    tok = db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(raw),
            AuthToken.purpose == "PASSWORD_RESET",
        )
    ).scalar_one_or_none()
    now = utcnow()
    expires_at = _as_utc(tok.expires_at) if tok else None
    if tok is None or tok.used_at is not None or expires_at is None or expires_at <= now:
        raise AuthError(400, "Reset link is invalid or has expired.")

    user = db.get(User, tok.user_id)
    if user is None or user.deleted_at is not None or not user.is_active:
        raise AuthError(400, "Reset link is invalid or has expired.")

    try:
        validate_password_policy(new_password, email=user.email)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    sender = get_email_sender(settings)

    user.password_hash = hash_password(new_password)
    # Invalidate all open reset tokens and revoke ALL active sessions.
    db.execute(
        update(AuthToken)
        .where(
            AuthToken.user_id == user.id,
            AuthToken.purpose == "PASSWORD_RESET",
            AuthToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    RATE_LIMITER.clear_failed_logins(user.email)

    record_activity(
        db,
        user_id=user.id,
        event_type="AUTH_PASSWORD_RESET_COMPLETED",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()

    sender.send(build_password_changed_notice(to_email=user.email, display_name=user.display_name))
    clear_session_cookie(response, settings)
    anon_csrf = generate_csrf_token("anon", settings.secret_key)
    set_csrf_cookie(response, anon_csrf, settings)
    return {"ok": True, "message": "Your password has been reset. Please log in with your new password."}


def update_profile_display_name(
    db: Session,
    *,
    user: User,
    display_name: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Update authenticated user's display_name (1-60 chars)."""
    try:
        clean_name = validate_display_name(display_name)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    managed_user = db.get(User, user.id)
    if managed_user is None or managed_user.deleted_at is not None:
        raise AuthError(401, "Authentication required.")

    managed_user.display_name = clean_name
    record_activity(
        db,
        user_id=managed_user.id,
        event_type="PROFILE_DISPLAY_NAME_UPDATED",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()
    db.refresh(managed_user)
    return {"ok": True, "user": user_public_dict(managed_user)}


def request_email_change(
    db: Session,
    *,
    user: User,
    new_email: str,
    current_password: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Send confirmation link to NEW email after verifying current password; old email stays active until confirmed."""
    managed_user = db.get(User, user.id)
    if managed_user is None or managed_user.deleted_at is not None:
        raise AuthError(401, "Authentication required.")

    _rate_limit_auth_action(
        bucket="change_email",
        ip_address=ip_address,
        email_key=managed_user.email,
        ip_limit=15,
        email_limit=5,
    )

    if not verify_password(managed_user.password_hash, current_password):
        raise AuthError(400, "Current password is incorrect.")

    try:
        norm_new = normalize_email(new_email)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    if norm_new == managed_user.email:
        raise AuthError(400, "New email address must differ from your current email.")

    sender = get_email_sender(settings)

    existing = db.execute(select(User).where(User.email == norm_new)).scalar_one_or_none()
    if existing is not None:
        # Generic rejection so callers cannot probe which addresses are registered.
        raise AuthError(400, "Unable to change to that email address.")

    now = utcnow()
    db.execute(
        update(AuthToken)
        .where(
            AuthToken.user_id == managed_user.id,
            AuthToken.purpose == "EMAIL_CHANGE",
            AuthToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    raw_token = generate_token()
    db.add(
        AuthToken(
            user_id=managed_user.id,
            purpose="EMAIL_CHANGE",
            token_hash=hash_token(raw_token),
            new_email=norm_new,
            expires_at=now + timedelta(hours=EMAIL_CHANGE_TTL_HOURS),
        )
    )

    sender.send(
        build_confirm_new_email_message(
            to_email=norm_new,
            display_name=managed_user.display_name,
            token=raw_token,
            app_base_url=settings.app_base_url,
        )
    )

    record_activity(
        db,
        user_id=managed_user.id,
        event_type="PROFILE_EMAIL_CHANGE_REQUESTED",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()
    return {
        "ok": True,
        "message": "Confirmation link sent to your new email address. Your current email stays active until confirmed.",
    }


def confirm_email_change_token(
    db: Session,
    *,
    token: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Complete email change from confirmation link and notify the old address."""
    raw = (token or "").strip()
    if not raw:
        raise AuthError(400, "Email change confirmation link is invalid or has expired.")

    tok = db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(raw),
            AuthToken.purpose == "EMAIL_CHANGE",
        )
    ).scalar_one_or_none()

    now = utcnow()
    expires_at = _as_utc(tok.expires_at) if tok else None
    if tok is None or tok.used_at is not None or expires_at is None or expires_at <= now or not tok.new_email:
        raise AuthError(400, "Email change confirmation link is invalid or has expired.")

    user = db.get(User, tok.user_id)
    if user is None or user.deleted_at is not None or not user.is_active:
        raise AuthError(400, "Email change confirmation link is invalid or has expired.")

    conflict = db.execute(
        select(User).where(User.email == tok.new_email, User.id != user.id)
    ).scalar_one_or_none()
    if conflict is not None:
        raise AuthError(400, "Unable to change to that email address.")

    sender = get_email_sender(settings)
    old_email = user.email
    user.email = tok.new_email
    user.email_verified_at = now
    tok.used_at = now

    record_activity(
        db,
        user_id=user.id,
        event_type="PROFILE_EMAIL_CHANGE_COMPLETED",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()
    db.refresh(user)

    sender.send(build_email_changed_old_address_notice(to_email=old_email, display_name=user.display_name))
    return {"ok": True, "message": "Your email address has been updated.", "user": user_public_dict(user)}


def change_user_password(
    db: Session,
    *,
    user: User,
    session: UserSession,
    current_password: str,
    new_password: str,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Verify current password, set new Argon2id hash, revoke all OTHER sessions, send notice."""
    managed_user = db.get(User, user.id)
    if managed_user is None or managed_user.deleted_at is not None:
        raise AuthError(401, "Authentication required.")

    _rate_limit_auth_action(
        bucket="change_password",
        ip_address=ip_address,
        email_key=managed_user.email,
        ip_limit=15,
        email_limit=5,
    )

    if not verify_password(managed_user.password_hash, current_password):
        raise AuthError(400, "Current password is incorrect.")

    try:
        validate_password_policy(new_password, email=managed_user.email)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    if current_password == new_password:
        raise AuthError(400, "New password must differ from your current password.")

    sender = get_email_sender(settings)
    now = utcnow()
    managed_user.password_hash = hash_password(new_password)

    # Revoke all OTHER active sessions while preserving the current session.
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == managed_user.id,
            UserSession.id != session.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )

    record_activity(
        db,
        user_id=managed_user.id,
        event_type="PROFILE_PASSWORD_CHANGED",
        status="SUCCESS",
        details={},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()

    sender.send(
        build_password_changed_notice(to_email=managed_user.email, display_name=managed_user.display_name)
    )
    return {"ok": True, "message": "Password changed. All other active sessions have been signed out."}


def delete_own_account(
    db: Session,
    *,
    user: User,
    current_password: str,
    confirm_text: str,
    response: Response,
    ip_address: str,
    settings: PlatformSettings,
) -> dict[str, Any]:
    """Soft-delete & anonymize user after sending account-deleted notice, keeping migration/activity history."""
    if (confirm_text or "").strip() != "DELETE":
        raise AuthError(400, "Type DELETE in confirmation box to delete your account.")

    managed_user = db.get(User, user.id)
    if managed_user is None or managed_user.deleted_at is not None:
        raise AuthError(401, "Authentication required.")

    if not verify_password(managed_user.password_hash, current_password):
        raise AuthError(400, "Current password is incorrect.")

    sender = get_email_sender(settings)
    original_email = managed_user.email
    original_name = managed_user.display_name

    # Send account-deleted confirmation BEFORE overwriting email/display_name.
    sender.send(build_account_deleted_notice(to_email=original_email, display_name=original_name))

    now = utcnow()
    managed_user.deleted_at = now
    managed_user.is_active = False
    managed_user.email = f"deleted-{managed_user.id}@anonymized.invalid"
    managed_user.display_name = "Deleted User"
    managed_user.password_hash = hash_password(generate_token(32))

    db.execute(
        update(UserSession)
        .where(UserSession.user_id == managed_user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.execute(
        update(AuthToken)
        .where(AuthToken.user_id == managed_user.id, AuthToken.used_at.is_(None))
        .values(used_at=now)
    )

    record_activity(
        db,
        user_id=managed_user.id,
        event_type="ACCOUNT_DELETED",
        status="SUCCESS",
        details={"anonymized": True},
        ip_address=ip_address,
        settings=settings,
    )
    db.commit()

    clear_session_cookie(response, settings)
    anon_csrf = generate_csrf_token("anon", settings.secret_key)
    set_csrf_cookie(response, anon_csrf, settings)
    return {"ok": True, "message": "Your account has been deleted.", "csrf_token": anon_csrf}
