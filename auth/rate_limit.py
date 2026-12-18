"""Thread-safe in-memory rate limiting and failed-login progressive cooldowns."""

from __future__ import annotations

import math
import time
from collections import deque
from threading import Lock


class RateLimitError(Exception):
    """Raised when a rate limit or account cooldown is exceeded."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        minutes = max(1, math.ceil(self.retry_after_seconds / 60))
        self.message = f"Too many attempts. Please try again in {minutes} minute(s)."
        super().__init__(self.message)


class AuthRateLimiter:
    """Sliding-window rate limiter keyed per IP and per normalized email, plus login cooldown."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._windows: dict[str, deque[float]] = {}
        self._failed_logins: dict[str, list[float]] = {}
        self._cooldowns: dict[str, float] = {}

    def reset(self) -> None:
        """Clear all recorded hits and cooldowns (used by test suites)."""
        with self._lock:
            self._windows.clear()
            self._failed_logins.clear()
            self._cooldowns.clear()

    def check_and_record(
        self,
        bucket: str,
        key: str,
        *,
        limit: int,
        window_seconds: int = 900,
    ) -> None:
        """Check whether ``(bucket, key)`` stays under ``limit`` in ``window_seconds``; record hit."""
        now = time.monotonic()
        full_key = f"{bucket}:{key}"
        with self._lock:
            q = self._windows.setdefault(full_key, deque())
            cutoff = now - window_seconds
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                retry_after = max(1, int(math.ceil((q[0] + window_seconds) - now)))
                raise RateLimitError(retry_after)
            q.append(now)

    def check_login_cooldown(self, email_key: str) -> None:
        """Reject login attempts while an account is in temporary failed-login cooldown."""
        now = time.monotonic()
        with self._lock:
            until = self._cooldowns.get(email_key)
            if until and until > now:
                raise RateLimitError(max(1, int(math.ceil(until - now))))
            if until and until <= now:
                self._cooldowns.pop(email_key, None)

    def record_failed_login(
        self,
        email_key: str,
        *,
        threshold: int = 5,
        cooldown_seconds: int = 300,
        window_seconds: int = 900,
    ) -> None:
        """Record a failed login for ``email_key`` and trigger a temporary cooldown after repeated failures."""
        now = time.monotonic()
        with self._lock:
            attempts = [ts for ts in self._failed_logins.get(email_key, []) if ts > now - window_seconds]
            attempts.append(now)
            self._failed_logins[email_key] = attempts
            if len(attempts) >= threshold:
                self._cooldowns[email_key] = now + cooldown_seconds

    def clear_failed_logins(self, email_key: str) -> None:
        """Reset failed-login counters after successful authentication."""
        with self._lock:
            self._failed_logins.pop(email_key, None)
            self._cooldowns.pop(email_key, None)


RATE_LIMITER = AuthRateLimiter()


def reset_rate_limiter() -> None:
    """Reset the shared auth rate limiter (for tests)."""
    RATE_LIMITER.reset()
