"""Pluggable HTTPS/Console transactional email delivery and templates."""

from __future__ import annotations

import html
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from platform_db.config import PlatformSettings, get_settings


class EmailConfigError(RuntimeError):
    """Raised when email delivery is misconfigured for the active environment."""


class EmailDeliveryError(RuntimeError):
    """Raised when an upstream HTTPS email API returns an error."""


@dataclass(slots=True)
class EmailMessage:
    """Outbound transactional email payload."""

    to_email: str
    subject: str
    text_body: str
    html_body: str
    template_name: str
    metadata: dict[str, Any] = field(default_factory=dict)


class EmailSender(ABC):
    """Abstract interface for email providers (console or HTTPS API)."""

    @abstractmethod
    def send(self, message: EmailMessage) -> None:
        """Deliver an outbound email message."""


class ConsoleEmailSender(EmailSender):
    """Local-only development backend printing messages and links to server stdout."""

    def __init__(self, app_env: str) -> None:
        if app_env != "local":
            raise EmailConfigError("Console email sender is allowed ONLY when APP_ENV='local'.")

    def send(self, message: EmailMessage) -> None:
        # Print only in local mode so developers and tests can inspect links directly.
        print(
            f"[LOCAL EMAIL ({message.template_name})] To: {message.to_email}\n"
            f"Subject: {message.subject}\n"
            f"{message.text_body}\n"
            "--- END EMAIL ---",
            flush=True,
        )


class ResendEmailSender(EmailSender):
    """HTTPS email delivery via Resend REST API (no SMTP)."""

    API_URL = "https://api.resend.com/emails"

    def __init__(
        self,
        api_key: str,
        from_email: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.from_email = from_email
        self._transport = transport

    def send(self, message: EmailMessage) -> None:
        try:
            with httpx.Client(timeout=10.0, transport=self._transport) as client:
                resp = client.post(
                    self.API_URL,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": self.from_email,
                        "to": [message.to_email],
                        "subject": message.subject,
                        "text": message.text_body,
                        "html": message.html_body,
                    },
                )
            if resp.status_code >= 400:
                raise EmailDeliveryError(f"Resend API failed with HTTP {resp.status_code}.")
        except httpx.HTTPError as exc:
            raise EmailDeliveryError("Failed to contact Resend email API.") from exc


class BrevoEmailSender(EmailSender):
    """HTTPS email delivery via Brevo REST API (no SMTP)."""

    API_URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(
        self,
        api_key: str,
        from_email: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.from_email = from_email
        self._transport = transport

    def send(self, message: EmailMessage) -> None:
        try:
            with httpx.Client(timeout=10.0, transport=self._transport) as client:
                resp = client.post(
                    self.API_URL,
                    headers={
                        "api-key": self.api_key,
                        "Content-Type": "application/json",
                    },
                    json={
                        "sender": {"email": self.from_email},
                        "to": [{"email": message.to_email}],
                        "subject": message.subject,
                        "textContent": message.text_body,
                        "htmlContent": message.html_body,
                    },
                )
            if resp.status_code >= 400:
                raise EmailDeliveryError(f"Brevo API failed with HTTP {resp.status_code}.")
        except httpx.HTTPError as exc:
            raise EmailDeliveryError("Failed to contact Brevo email API.") from exc


def get_email_sender(
    settings: PlatformSettings | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> EmailSender:
    """Resolve the active EmailSender based on APP_ENV and EMAIL_PROVIDER."""
    cfg = settings or get_settings()
    provider = (cfg.email_provider or "").strip().lower()

    if not provider:
        if cfg.app_env == "local":
            provider = "console"
        else:
            raise EmailConfigError(
                "EMAIL_PROVIDER must be configured ('brevo' or 'resend') in staging and production."
            )

    if provider == "console":
        if cfg.app_env != "local":
            raise EmailConfigError("Console email provider is only allowed when APP_ENV='local'.")
        return ConsoleEmailSender(cfg.app_env)

    if provider in ("resend", "brevo"):
        if not cfg.email_api_key or not cfg.email_from:
            raise EmailConfigError(
                f"EMAIL_API_KEY and EMAIL_FROM must be set when EMAIL_PROVIDER='{provider}'."
            )
        if provider == "resend":
            return ResendEmailSender(cfg.email_api_key, cfg.email_from, transport=transport)
        return BrevoEmailSender(cfg.email_api_key, cfg.email_from, transport=transport)

    raise EmailConfigError(f"Unsupported EMAIL_PROVIDER: '{provider}'. Use 'console' (local only), 'brevo', or 'resend'.")


def _wrap_html(title: str, body_html: str) -> str:
    safe_title = html.escape(title)
    return (
        "<!DOCTYPE html><html><body style=\"font-family:Arial,sans-serif;color:#111827;line-height:1.5;\">"
        f"<div style=\"max-width:560px;margin:24px auto;padding:20px;border:1px solid #e5e7eb;border-radius:8px;\">"
        f"<h2 style=\"margin-top:0;\">{safe_title}</h2>"
        f"{body_html}"
        "<p style=\"color:#6b7280;font-size:12px;margin-top:24px;\">Database Migration Validator</p>"
        "</div></body></html>"
    )


def build_verify_email_message(
    *,
    to_email: str,
    display_name: str,
    token: str,
    app_base_url: str,
) -> EmailMessage:
    """Build verification email template with 24-hour single-use link."""
    verify_url = f"{app_base_url.rstrip('/')}/#verify-email?token={token}"
    safe_name = html.escape(display_name)
    safe_url = html.escape(verify_url)
    subject = "Verify your email for Database Migration Validator"
    text_body = (
        f"Hello {display_name},\n\n"
        "Please verify your email address by opening this link (expires in 24 hours):\n"
        f"{verify_url}\n\n"
        "If you did not create an account, you can safely ignore this message."
    )
    html_body = _wrap_html(
        subject,
        f"<p>Hello {safe_name},</p>"
        "<p>Please verify your email address by clicking the link below (expires in 24 hours):</p>"
        f"<p><a href=\"{safe_url}\">Verify Email Address</a></p>"
        "<p>If you did not create an account, you can safely ignore this email.</p>",
    )
    return EmailMessage(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        template_name="verify_email",
        metadata={"url": verify_url},
    )


def build_reset_password_message(
    *,
    to_email: str,
    display_name: str,
    token: str,
    app_base_url: str,
) -> EmailMessage:
    """Build password reset template with 1-hour single-use link."""
    reset_url = f"{app_base_url.rstrip('/')}/#reset-password?token={token}"
    safe_name = html.escape(display_name)
    safe_url = html.escape(reset_url)
    subject = "Reset your password — Database Migration Validator"
    text_body = (
        f"Hello {display_name},\n\n"
        "We received a password reset request for your account. Open this link within 1 hour:\n"
        f"{reset_url}\n\n"
        "If you did not request a password reset, you can safely ignore this email."
    )
    html_body = _wrap_html(
        subject,
        f"<p>Hello {safe_name},</p>"
        "<p>We received a password reset request for your account. This link expires in 1 hour:</p>"
        f"<p><a href=\"{safe_url}\">Reset Password</a></p>"
        "<p>If you did not request a password reset, you can ignore this message.</p>",
    )
    return EmailMessage(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        template_name="reset_password",
        metadata={"url": reset_url},
    )


def build_confirm_new_email_message(
    *,
    to_email: str,
    display_name: str,
    token: str,
    app_base_url: str,
) -> EmailMessage:
    """Build email change confirmation template sent to the NEW email address."""
    confirm_url = f"{app_base_url.rstrip('/')}/#confirm-email-change?token={token}"
    safe_name = html.escape(display_name)
    safe_url = html.escape(confirm_url)
    subject = "Confirm your new email address — Database Migration Validator"
    text_body = (
        f"Hello {display_name},\n\n"
        "Confirm your new email address by opening this link (expires in 24 hours):\n"
        f"{confirm_url}\n\n"
        "If you did not request this change, you can ignore this message."
    )
    html_body = _wrap_html(
        subject,
        f"<p>Hello {safe_name},</p>"
        "<p>Please confirm your new email address using the link below (expires in 24 hours):</p>"
        f"<p><a href=\"{safe_url}\">Confirm New Email</a></p>"
        "<p>If you did not request this change, you can ignore this message.</p>",
    )
    return EmailMessage(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        template_name="confirm_new_email",
        metadata={"url": confirm_url},
    )


def build_password_changed_notice(
    *,
    to_email: str,
    display_name: str,
) -> EmailMessage:
    """Build security notice sent when an account password is changed or reset."""
    safe_name = html.escape(display_name)
    subject = "Your password was changed — Database Migration Validator"
    text_body = (
        f"Hello {display_name},\n\n"
        "This is a confirmation that your Database Migration Validator password was recently changed.\n"
        "If this was not you, please reset your password immediately."
    )
    html_body = _wrap_html(
        subject,
        f"<p>Hello {safe_name},</p>"
        "<p>This confirms that your Database Migration Validator password was recently changed.</p>"
        "<p>If this was not you, please reset your password immediately.</p>",
    )
    return EmailMessage(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        template_name="password_changed",
    )


def build_email_changed_old_address_notice(
    *,
    to_email: str,
    display_name: str,
) -> EmailMessage:
    """Notify the old email address after an email change completes (without exposing the new address if unwanted)."""
    safe_name = html.escape(display_name)
    subject = "Your account email was updated — Database Migration Validator"
    text_body = (
        f"Hello {display_name},\n\n"
        "The email address on your Database Migration Validator account was successfully changed.\n"
        "If you did not authorize this change, please contact support immediately."
    )
    html_body = _wrap_html(
        subject,
        f"<p>Hello {safe_name},</p>"
        "<p>The email address on your Database Migration Validator account was successfully changed.</p>"
        "<p>If you did not authorize this change, please contact support immediately.</p>",
    )
    return EmailMessage(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        template_name="email_changed_notice",
    )


def build_account_deleted_notice(
    *,
    to_email: str,
    display_name: str,
) -> EmailMessage:
    """Build confirmation email sent immediately before soft-deleting and anonymizing an account."""
    safe_name = html.escape(display_name)
    subject = "Your account has been deleted — Database Migration Validator"
    text_body = (
        f"Hello {display_name},\n\n"
        "Your Database Migration Validator account has been deleted and your personal profile details "
        "have been anonymized. All active sessions have been signed out."
    )
    html_body = _wrap_html(
        subject,
        f"<p>Hello {safe_name},</p>"
        "<p>Your Database Migration Validator account has been deleted and your personal profile details "
        "have been anonymized. All active sessions have been signed out.</p>",
    )
    return EmailMessage(
        to_email=to_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        template_name="account_deleted",
    )
