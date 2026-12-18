"""Per-tenant and per-session isolated runtime state (replaces shared global STATE)."""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from adapters.base import ConnectionConfig
from migrate import TableMigrationResult
from validate import TableValidationResult
from web.demo_workspace import DemoWorkspaceManager

WORKSPACE_COOKIE_NAME = "dmv_ws"
_WS_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,96}$")


@dataclass
class TenantContext:
    """Isolated runtime state for a single `(owner_user_id, session_id)` workspace."""

    tenant_key: str
    owner_user_id: str | None
    session_id: str
    lock: threading.RLock = field(default_factory=threading.RLock)
    current_mode: str = "mode1"
    migration_results: list[TableMigrationResult] = field(default_factory=list)
    validation_results: list[TableValidationResult] = field(default_factory=list)
    generated_at: str | None = None
    last_source: ConnectionConfig | None = None
    last_target: ConnectionConfig | None = None
    is_demo: bool = False
    run_mode: str | None = None
    run_id: str | None = None
    extra_target_tables: list[str] = field(default_factory=list)
    created_demo_databases: list[dict[str, Any]] = field(default_factory=list)
    server_fingerprints: dict[tuple[str, str, int | None], dict[str, Any]] = field(default_factory=dict)
    target_database_name: str | None = None
    database_created: bool = False
    same_server: bool = False
    created_by_app: bool = False
    demo_metrics: dict[str, Any] | None = None
    demo_baseline_summary: dict[str, Any] | None = None
    demo_break_changes: list[dict[str, Any]] = field(default_factory=list)
    demo_dir: Path | None = None
    last_touched_at: float = field(default_factory=time.time)

    def touch(self) -> None:
        self.last_touched_at = time.time()


class TenantRuntimeManager:
    """Concurrency-safe registry managing per-tenant contexts, job ownership, and idempotency."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._contexts: dict[str, TenantContext] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._idempotency: dict[tuple[str, str, str], str] = {}
        self.demo_workspaces = DemoWorkspaceManager()

    @staticmethod
    def is_valid_ws_token(raw: str | None) -> bool:
        return bool(raw and _WS_TOKEN_RE.fullmatch(raw.strip()))

    @staticmethod
    def new_ws_token() -> str:
        return secrets.token_urlsafe(24)

    @staticmethod
    def build_tenant_key(owner_user_id: str | None, session_id: str) -> str:
        owner_part = str(owner_user_id) if owner_user_id else "anon"
        return f"{owner_part}:{session_id}"

    def get_context(self, owner_user_id: str | None, session_id: str) -> TenantContext:
        key = self.build_tenant_key(owner_user_id, session_id)
        with self._lock:
            ctx = self._contexts.get(key)
            if ctx is None:
                ctx = TenantContext(
                    tenant_key=key,
                    owner_user_id=str(owner_user_id) if owner_user_id else None,
                    session_id=session_id,
                )
                self._contexts[key] = ctx
            ctx.touch()
            return ctx

    def register_job(self, job_record: dict[str, Any]) -> None:
        job_id = str(job_record["job_id"])
        with self._lock:
            self._jobs[job_id] = dict(job_record)

    def update_job(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(fields)

    def get_job_raw(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job is not None else None

    def delete_job_for_tests(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)

    def lookup_idempotent_job(self, tenant_key: str, endpoint: str, key: str | None) -> str | None:
        if not key or not key.strip():
            return None
        clean_key = key.strip()[:128]
        with self._lock:
            existing_job_id = self._idempotency.get((tenant_key, endpoint, clean_key))
            if existing_job_id and existing_job_id in self._jobs:
                return existing_job_id
            return None

    def record_idempotent_job(self, tenant_key: str, endpoint: str, key: str | None, job_id: str) -> None:
        if not key or not key.strip():
            return
        clean_key = key.strip()[:128]
        with self._lock:
            self._idempotency[(tenant_key, endpoint, clean_key)] = job_id

    def clear_session(self, owner_user_id: str | None, session_id: str | None) -> None:
        """Clear runtime credentials, ephemeral context, and idle demo files for a logged-out session."""
        norm_owner = str(owner_user_id) if owner_user_id else None
        with self._lock:
            keys_to_drop: list[str] = []
            for key, ctx in self._contexts.items():
                if norm_owner and ctx.owner_user_id == norm_owner:
                    if session_id is None or ctx.session_id == session_id:
                        keys_to_drop.append(key)
                elif session_id and ctx.session_id == session_id and ctx.owner_user_id is None:
                    keys_to_drop.append(key)

            sids_to_clean: list[tuple[str | None, str]] = []
            for key in keys_to_drop:
                ctx = self._contexts.pop(key, None)
                if ctx is not None:
                    ctx.last_source = None
                    ctx.last_target = None
                    ctx.created_demo_databases.clear()
                    sids_to_clean.append((ctx.owner_user_id, ctx.session_id))

            for idem_key in [k for k in self._idempotency if k[0] in keys_to_drop]:
                self._idempotency.pop(idem_key, None)

        if session_id:
            self.demo_workspaces.cleanup_session(norm_owner, session_id, force_if_idle_only=True)
        for owner_val, sid_val in sids_to_clean:
            self.demo_workspaces.cleanup_session(owner_val, sid_val, force_if_idle_only=True)

    def reset_all_for_tests(self) -> None:
        with self._lock:
            self._contexts.clear()
            self._jobs.clear()
            self._idempotency.clear()
        self.demo_workspaces.reset_all_for_tests()


TENANT_MANAGER = TenantRuntimeManager()
