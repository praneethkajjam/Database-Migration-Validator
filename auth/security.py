"""Security primitives: Argon2id password hashing, tokens, CSRF, and input validation."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from email_validator import EmailNotValidError, validate_email

_PASSWORD_HASHER = PasswordHasher()

# Precomputed once at import so unknown-email logins incur real Argon2 verification work.
_DUMMY_PASSWORD_HASH: Final[str] = _PASSWORD_HASHER.hash("Dummy-Constant-Timing-Verify-Key-2026!")

# Ephemeral runtime fallback key used ONLY when SECRET_KEY is unset (e.g. local dev / tests).
_EPHEMERAL_FALLBACK_KEY: Final[str] = secrets.token_urlsafe(32)

PASSWORD_MIN_LENGTH: Final[int] = 10
PASSWORD_MAX_LENGTH: Final[int] = 128

COMMON_PASSWORDS: Final[frozenset[str]] = frozenset(
    {
        "1234567890",
        "0123456789",
        "0000000000",
        "1111111111",
        "password123",
        "password1234",
        "password!123",
        "qwerty1234",
        "qwertyuiop",
        "letmein123",
        "admin12345",
        "administrator",
        "welcome123",
        "iloveyou12",
        "passw0rd12",
        "abc1234567",
        "changeme12",
        "trustno123",
        "dragon1234",
        "football12",
    }
)


def normalize_email(raw_email: str) -> str:
    """Strip and lowercase an email address and validate its syntax cleanly."""
    if not isinstance(raw_email, str):
        raise ValueError("Please enter a valid email address.")
    cleaned = raw_email.strip().lower()
    if not cleaned or len(cleaned) > 320:
        raise ValueError("Please enter a valid email address.")
    try:
        info = validate_email(cleaned, check_deliverability=False)
        return info.normalized.lower()
    except EmailNotValidError as exc:
        raise ValueError("Please enter a valid email address.") from exc


def validate_display_name(raw_name: str) -> str:
    """Validate and clean plain-text display_name (1-60 chars, no control characters)."""
    if not isinstance(raw_name, str):
        raise ValueError("Display name is required.")
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", raw_name).strip()
    if not (1 <= len(cleaned) <= 60):
        raise ValueError("Display name must be between 1 and 60 characters.")
    return cleaned


def validate_password_policy(password: str, email: str | None = None) -> None:
    """Enforce password length (10-128) and reject trivial/common passwords without truncation."""
    if not isinstance(password, str):
        raise ValueError("Password is required.")
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Password must be at most {PASSWORD_MAX_LENGTH} characters long.")

    lowered = password.strip().lower()
    if lowered in COMMON_PASSWORDS:
        raise ValueError("That password is too common. Please choose a stronger password.")
    if email and lowered == email.strip().lower():
        raise ValueError("Password cannot be the same as your email address.")


def hash_password(password: str) -> str:
    """Hash a full password with Argon2id without truncation."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    """Verify a password against an Argon2id hash in constant-time."""
    if not stored_hash or not isinstance(password, str):
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, password))
    except (VerifyMismatchError, InvalidHashError):
        return False


def verify_dummy_password(password: str) -> None:
    """Execute Argon2 verification against a dummy hash for unknown accounts."""
    verify_password(_DUMMY_PASSWORD_HASH, password if isinstance(password, str) else "")


def generate_token(nbytes: int = 32) -> str:
    """Generate a URL-safe cryptographically random token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Hash a raw token with SHA-256 so raw tokens are never stored in the database."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _signing_key(secret_key: str | None) -> bytes:
    raw = (secret_key or "").strip() or _EPHEMERAL_FALLBACK_KEY
    return raw.encode("utf-8")


def hash_ip(ip_address: str | None, secret_key: str | None = None) -> str | None:
    """Return a keyed SHA-256 digest of a client IP address (never store raw IP)."""
    if not ip_address:
        return None
    cleaned = ip_address.strip()
    if not cleaned:
        return None
    return hmac.new(_signing_key(secret_key), cleaned.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_csrf_token(binding_id: str, secret_key: str | None = None) -> str:
    """Create an HMAC-signed CSRF token bound to either a session token hash or anonymous nonce."""
    nonce = secrets.token_urlsafe(24)
    msg = f"{binding_id}:{nonce}".encode("utf-8")
    sig = hmac.new(_signing_key(secret_key), msg, hashlib.sha256).hexdigest()
    return f"{nonce}.{sig}"


def verify_csrf_token(token: str | None, binding_id: str, secret_key: str | None = None) -> bool:
    """Verify a submitted CSRF token against the current binding id (session or cookie nonce)."""
    if not token or not binding_id or "." not in token:
        return False
    nonce, provided_sig = token.split(".", 1)
    if not nonce or not provided_sig:
        return False
    msg = f"{binding_id}:{nonce}".encode("utf-8")
    expected_sig = hmac.new(_signing_key(secret_key), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_sig, expected_sig)
