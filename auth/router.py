"""FastAPI router for Phase 3 authentication and profile management."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from auth.email_service import EmailConfigError, EmailDeliveryError
from auth.service import (
    AuthError,
    change_user_password,
    complete_password_reset,
    confirm_email_change_token,
    delete_own_account,
    ensure_csrf_token_for_request,
    extract_client_ip,
    login_user,
    logout_all_sessions,
    logout_current_session,
    register_user,
    request_email_change,
    request_password_reset,
    resend_verification_email,
    resolve_session_and_user,
    update_profile_display_name,
    user_public_dict,
    verify_email_token,
)
from auth.service import validate_csrf_for_request
from platform_db.config import get_settings
from platform_db.database import get_session_factory
from platform_db.models import User, UserSession

router = APIRouter(tags=["authentication"])


def _get_auth_db() -> Session:
    factory = get_session_factory()
    if factory is None:
        raise HTTPException(
            status_code=503,
            detail="Authentication requires a configured platform PostgreSQL database.",
        )
    db = factory()
    try:
        yield db
    finally:
        db.close()


def _require_csrf(request: Request, submitted_token: str | None = None) -> tuple[UserSession | None, User | None]:
    settings = get_settings()
    session, user = resolve_session_and_user(request, settings=settings, slide_expiry=False)
    try:
        validate_csrf_for_request(request, session, settings, submitted_field_token=submitted_token)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return session, user


def _require_authenticated_user(
    request: Request,
    response: Response,
) -> tuple[UserSession, User]:
    settings = get_settings()
    session, user = resolve_session_and_user(request, response, settings=settings, slide_expiry=True)
    if session is None or user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return session, user


def _handle_auth_exception(exc: Exception) -> JSONResponse:
    if isinstance(exc, AuthError):
        payload: dict[str, Any] = {"detail": exc.detail}
        if exc.code:
            payload["code"] = exc.code
        if exc.can_resend:
            payload["can_resend"] = True
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return JSONResponse(status_code=exc.status_code, content=payload, headers=headers)
    if isinstance(exc, EmailConfigError):
        return JSONResponse(status_code=503, content={"detail": str(exc)})
    if isinstance(exc, EmailDeliveryError):
        return JSONResponse(
            status_code=502,
            content={"detail": "Unable to send email right now. Please try again later."},
        )
    raise exc


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class RegisterPayload(BaseModel):
    email: str
    display_name: str
    password: str
    csrf_token: str | None = None


class TokenPayload(BaseModel):
    token: str
    csrf_token: str | None = None


class EmailPayload(BaseModel):
    email: str
    csrf_token: str | None = None


class LoginPayload(BaseModel):
    email: str
    password: str
    csrf_token: str | None = None


class ResetPasswordPayload(BaseModel):
    token: str
    new_password: str
    csrf_token: str | None = None


class UpdateProfilePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    display_name: str
    role: str | None = None
    csrf_token: str | None = None


class ChangeEmailPayload(BaseModel):
    new_email: str
    current_password: str
    csrf_token: str | None = None


class ChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str
    csrf_token: str | None = None


class DeleteAccountPayload(BaseModel):
    current_password: str
    confirm_text: str
    csrf_token: str | None = None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("/api/auth/csrf")
def get_csrf_token(request: Request, response: Response) -> dict[str, str]:
    """Issue/return CSRF token bound to the current session or anonymous browser cookie."""
    settings = get_settings()
    session, _ = resolve_session_and_user(request, response, settings=settings, slide_expiry=False)
    token = ensure_csrf_token_for_request(request, response, session, settings)
    return {"csrf_token": token}


@router.get("/api/auth/me")
def get_current_user_info(request: Request, response: Response) -> dict[str, Any]:
    """Return current authentication state, AUTH_REQUIRED status, CSRF token, and safe user info."""
    settings = get_settings()
    session, user = resolve_session_and_user(request, response, settings=settings, slide_expiry=True)
    csrf_token = ensure_csrf_token_for_request(request, response, session, settings)
    return {
        "authenticated": user is not None,
        "auth_required": settings.auth_required,
        "platform_db_configured": settings.has_platform_db,
        "user": user_public_dict(user) if user is not None else None,
        "csrf_token": csrf_token,
    }


@router.post("/api/auth/register")
def api_register(
    payload: RegisterPayload,
    request: Request,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return register_user(
            db,
            email=payload.email,
            display_name=payload.display_name,
            password=payload.password,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.post("/api/auth/verify-email")
def api_verify_email(
    payload: TokenPayload,
    request: Request,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return verify_email_token(
            db,
            token=payload.token,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except AuthError as exc:
        return _handle_auth_exception(exc)


@router.post("/api/auth/resend-verification")
def api_resend_verification(
    payload: EmailPayload,
    request: Request,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return resend_verification_email(
            db,
            email=payload.email,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.post("/api/auth/login")
def api_login(
    payload: LoginPayload,
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return login_user(
            db,
            request=request,
            response=response,
            email=payload.email,
            password=payload.password,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except AuthError as exc:
        return _handle_auth_exception(exc)


@router.post("/api/auth/logout")
def api_logout(
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    from web.tenant_state import TENANT_MANAGER, WORKSPACE_COOKIE_NAME

    session, user = _require_csrf(request)
    settings = get_settings()
    result = logout_current_session(
        db,
        session=session,
        user=user,
        response=response,
        ip_address=extract_client_ip(request),
        settings=settings,
    )
    TENANT_MANAGER.clear_session(str(user.id), request.cookies.get(WORKSPACE_COOKIE_NAME))
    return result


@router.post("/api/auth/logout-all")
def api_logout_all(
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    from web.tenant_state import TENANT_MANAGER

    session, user = _require_authenticated_user(request, response)
    settings = get_settings()
    try:
        validate_csrf_for_request(request, session, settings)
    except AuthError as exc:
        return _handle_auth_exception(exc)
    result = logout_all_sessions(
        db,
        user=user,
        response=response,
        ip_address=extract_client_ip(request),
        settings=settings,
    )
    TENANT_MANAGER.clear_session(str(user.id), None)
    return result


@router.post("/api/auth/forgot-password")
def api_forgot_password(
    payload: EmailPayload,
    request: Request,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return request_password_reset(
            db,
            email=payload.email,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.post("/api/auth/reset-password")
def api_reset_password(
    payload: ResetPasswordPayload,
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return complete_password_reset(
            db,
            token=payload.token,
            new_password=payload.new_password,
            response=response,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.patch("/api/profile")
def api_update_profile(
    payload: UpdateProfilePayload,
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    session, user = _require_authenticated_user(request, response)
    settings = get_settings()
    try:
        validate_csrf_for_request(request, session, settings, submitted_field_token=payload.csrf_token)
        if payload.role is not None or (payload.model_extra and "role" in payload.model_extra):
            raise HTTPException(status_code=403, detail="Users cannot modify their own role.")
        protected_extra = set((payload.model_extra or {}).keys()) & {
            "id",
            "is_active",
            "email_verified",
            "email_verified_at",
            "deleted_at",
            "password_hash",
        }
        if protected_extra:
            raise HTTPException(status_code=403, detail="You cannot modify protected account fields.")
        return update_profile_display_name(
            db,
            user=user,
            display_name=payload.display_name,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except AuthError as exc:
        return _handle_auth_exception(exc)


@router.post("/api/profile/change-email")
def api_change_email(
    payload: ChangeEmailPayload,
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    session, user = _require_authenticated_user(request, response)
    settings = get_settings()
    try:
        validate_csrf_for_request(request, session, settings, submitted_field_token=payload.csrf_token)
        return request_email_change(
            db,
            user=user,
            new_email=payload.new_email,
            current_password=payload.current_password,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.post("/api/profile/confirm-email-change")
def api_confirm_email_change(
    payload: TokenPayload,
    request: Request,
    db: Session = Depends(_get_auth_db),
) -> Any:
    _require_csrf(request, payload.csrf_token)
    settings = get_settings()
    try:
        return confirm_email_change_token(
            db,
            token=payload.token,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.post("/api/profile/change-password")
def api_change_password(
    payload: ChangePasswordPayload,
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    session, user = _require_authenticated_user(request, response)
    settings = get_settings()
    try:
        validate_csrf_for_request(request, session, settings, submitted_field_token=payload.csrf_token)
        return change_user_password(
            db,
            user=user,
            session=session,
            current_password=payload.current_password,
            new_password=payload.new_password,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)


@router.delete("/api/profile")
def api_delete_profile(
    payload: DeleteAccountPayload,
    request: Request,
    response: Response,
    db: Session = Depends(_get_auth_db),
) -> Any:
    from web.tenant_state import TENANT_MANAGER

    session, user = _require_authenticated_user(request, response)
    settings = get_settings()
    try:
        validate_csrf_for_request(request, session, settings, submitted_field_token=payload.csrf_token)
        result = delete_own_account(
            db,
            user=user,
            current_password=payload.current_password,
            confirm_text=payload.confirm_text,
            response=response,
            ip_address=extract_client_ip(request),
            settings=settings,
        )
        TENANT_MANAGER.clear_session(str(user.id), None)
        return result
    except (AuthError, EmailConfigError, EmailDeliveryError) as exc:
        return _handle_auth_exception(exc)
