"""Per-session isolated temporary directories for Demo (Mode 3) executions."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,96}$")
DEFAULT_ABANDONED_TTL_SECONDS = 3600


class DemoWorkspaceAccessError(PermissionError):
    """Raised on path traversal or cross-session temporary workspace access."""


@dataclass
class DemoWorkspaceEntry:
    workspace_id: str
    owner_user_id: str | None
    session_id: str
    path: Path
    created_at: float
    last_accessed_at: float
    active_jobs: int = 0


def default_demo_workspaces_root() -> Path:
    """Return the system temp root for isolated demo workspaces (never inside static/)."""
    custom = (os.getenv("DEMO_WORKSPACES_ROOT") or "").strip()
    root = Path(custom) if custom else (Path(tempfile.gettempdir()) / "dmv_demo_workspaces")
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def validate_safe_relative_filename(filename: str) -> str:
    """Reject empty names, slashes, parent-dir traversal, or null bytes."""
    raw = str(filename or "")
    if (
        not raw
        or "\x00" in raw
        or "/" in raw
        or "\\" in raw
        or raw in {".", ".."}
        or ".." in raw
    ):
        raise DemoWorkspaceAccessError("Invalid temporary filename.")
    return raw


class DemoWorkspaceManager:
    """Thread-safe manager mapping `(owner_user_id, session_id)` to private temp directories."""

    def __init__(self, root: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._custom_root = root.resolve() if root is not None else None
        self._entries: dict[tuple[str | None, str], DemoWorkspaceEntry] = {}
        self._by_id: dict[str, tuple[str | None, str]] = {}

    def get_root(self) -> Path:
        if self._custom_root is not None:
            self._custom_root.mkdir(parents=True, exist_ok=True)
            return self._custom_root
        return default_demo_workspaces_root()

    @staticmethod
    def _validate_session_id(session_id: str) -> str:
        cleaned = str(session_id or "").strip()
        if not _SAFE_TOKEN_RE.fullmatch(cleaned):
            raise DemoWorkspaceAccessError("Invalid demo session identifier.")
        return cleaned

    def get_or_create(self, owner_user_id: str | None, session_id: str) -> DemoWorkspaceEntry:
        """Return or provision a cryptographically unpredictable temp directory for this session."""
        norm_owner = str(owner_user_id) if owner_user_id else None
        clean_sid = self._validate_session_id(session_id)
        key = (norm_owner, clean_sid)
        root = self.get_root()

        with self._lock:
            existing = self._entries.get(key)
            if existing is not None:
                if not existing.path.is_relative_to(root):
                    raise DemoWorkspaceAccessError("Workspace path escaped sandbox root.")
                existing.path.mkdir(parents=True, exist_ok=True)
                existing.last_accessed_at = time.time()
                return existing

            ws_id = f"demo_{secrets.token_urlsafe(18)}"
            ws_path = (root / ws_id).resolve()
            if not ws_path.is_relative_to(root) or ws_path == root:
                raise DemoWorkspaceAccessError("Invalid generated demo workspace path.")
            ws_path.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(ws_path, 0o700)
            except OSError:
                pass
            now = time.time()
            entry = DemoWorkspaceEntry(
                workspace_id=ws_id,
                owner_user_id=norm_owner,
                session_id=clean_sid,
                path=ws_path,
                created_at=now,
                last_accessed_at=now,
                active_jobs=0,
            )
            self._entries[key] = entry
            self._by_id[ws_id] = key
            return entry

    def get_existing(self, owner_user_id: str | None, session_id: str) -> DemoWorkspaceEntry | None:
        norm_owner = str(owner_user_id) if owner_user_id else None
        clean_sid = self._validate_session_id(session_id)
        with self._lock:
            entry = self._entries.get((norm_owner, clean_sid))
            if entry is not None:
                entry.last_accessed_at = time.time()
            return entry

    def get_by_workspace_id(
        self,
        workspace_id: str,
        *,
        owner_user_id: str | None,
        session_id: str,
    ) -> DemoWorkspaceEntry:
        """Fetch workspace ONLY when both owner_user_id and session_id match the creator."""
        norm_owner = str(owner_user_id) if owner_user_id else None
        clean_sid = self._validate_session_id(session_id)
        if not _SAFE_TOKEN_RE.fullmatch(str(workspace_id or "").strip()):
            raise DemoWorkspaceAccessError("Invalid demo workspace identifier.")
        with self._lock:
            key = self._by_id.get(workspace_id)
            if key is None:
                raise DemoWorkspaceAccessError("Demo workspace not found.")
            entry = self._entries.get(key)
            if entry is None:
                raise DemoWorkspaceAccessError("Demo workspace not found.")
            if entry.owner_user_id != norm_owner or entry.session_id != clean_sid:
                raise DemoWorkspaceAccessError("Access denied to another session's demo workspace.")
            entry.last_accessed_at = time.time()
            return entry

    def resolve_child_path(self, entry: DemoWorkspaceEntry, filename: str) -> Path:
        """Safely resolve a file inside an isolated demo workspace (blocks path traversal)."""
        safe_name = validate_safe_relative_filename(filename)
        root = self.get_root()
        ws_resolved = entry.path.resolve()
        if not ws_resolved.is_relative_to(root):
            raise DemoWorkspaceAccessError("Workspace outside demo root.")
        candidate = (ws_resolved / safe_name).resolve()
        if candidate.parent != ws_resolved or not candidate.is_relative_to(ws_resolved):
            raise DemoWorkspaceAccessError("Path traversal attempt blocked.")
        return candidate

    def mark_job_started(self, owner_user_id: str | None, session_id: str) -> DemoWorkspaceEntry:
        norm_owner = str(owner_user_id) if owner_user_id else None
        clean_sid = self._validate_session_id(session_id)
        entry = self.get_or_create(norm_owner, clean_sid)
        with self._lock:
            entry.active_jobs += 1
            entry.last_accessed_at = time.time()
        return entry

    def mark_job_finished(self, owner_user_id: str | None, session_id: str) -> None:
        norm_owner = str(owner_user_id) if owner_user_id else None
        try:
            clean_sid = self._validate_session_id(session_id)
        except DemoWorkspaceAccessError:
            return
        with self._lock:
            entry = self._entries.get((norm_owner, clean_sid))
            if entry is not None:
                entry.active_jobs = max(entry.active_jobs - 1, 0)
                entry.last_accessed_at = time.time()

    def cleanup_session(
        self,
        owner_user_id: str | None,
        session_id: str,
        *,
        force_if_idle_only: bool = True,
    ) -> bool:
        """Delete ONLY the caller's session workspace directory when safe to do so."""
        norm_owner = str(owner_user_id) if owner_user_id else None
        try:
            clean_sid = self._validate_session_id(session_id)
        except DemoWorkspaceAccessError:
            return False

        key = (norm_owner, clean_sid)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False
            if force_if_idle_only and entry.active_jobs > 0:
                return False
            self._entries.pop(key, None)
            self._by_id.pop(entry.workspace_id, None)
            path_to_remove = entry.path

        root = self.get_root()
        resolved = path_to_remove.resolve()
        if resolved.is_relative_to(root) and resolved != root and resolved.exists():
            shutil.rmtree(resolved, ignore_errors=True)
        return True

    def cleanup_abandoned(
        self,
        *,
        max_idle_seconds: float = DEFAULT_ABANDONED_TTL_SECONDS,
        now: float | None = None,
    ) -> list[str]:
        """Remove abandoned idle workspaces and stale orphaned disk directories past TTL."""
        current_ts = now if now is not None else time.time()
        root = self.get_root()
        to_delete: list[tuple[str, Path]] = []
        active_paths: set[Path] = set()

        with self._lock:
            for key, entry in list(self._entries.items()):
                resolved = entry.path.resolve()
                if entry.active_jobs > 0:
                    active_paths.add(resolved)
                    continue
                if (current_ts - entry.last_accessed_at) >= max_idle_seconds:
                    self._entries.pop(key, None)
                    self._by_id.pop(entry.workspace_id, None)
                    to_delete.append((entry.workspace_id, resolved))
                else:
                    active_paths.add(resolved)

        # Also sweep orphaned on-disk workspace directories older than TTL that aren't active
        if root.exists():
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                resolved_child = child.resolve()
                if resolved_child in active_paths:
                    continue
                if any(resolved_child == p for _, p in to_delete):
                    continue
                try:
                    mtime = child.stat().st_mtime
                except OSError:
                    continue
                if (current_ts - mtime) >= max_idle_seconds:
                    to_delete.append((child.name, resolved_child))

        removed: list[str] = []
        for ws_id, resolved in to_delete:
            if resolved.is_relative_to(root) and resolved != root and resolved.exists():
                shutil.rmtree(resolved, ignore_errors=True)
                removed.append(ws_id)
        return removed

    def reset_all_for_tests(self) -> None:
        with self._lock:
            paths = [e.path for e in self._entries.values()]
            self._entries.clear()
            self._by_id.clear()
        root = self.get_root()
        for p in paths:
            resolved = p.resolve()
            if resolved.is_relative_to(root) and resolved != root and resolved.exists():
                shutil.rmtree(resolved, ignore_errors=True)
