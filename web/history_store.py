"""Swappable history storage adapter for Mode 1 migration and validation runs."""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_HISTORY_DB_PATH = Path("data") / "history.db"
logger = logging.getLogger(__name__)

_CATEGORY_RANK = {
    "missing": 0,
    "failed": 1,
    "partial": 2,
    "correct": 3,
}

_RUN_TYPE_TO_DB = {
    "migrated and validated": "MIGRATE_AND_VALIDATE",
    "migrate_and_validate": "MIGRATE_AND_VALIDATE",
    "validated only": "VALIDATE_ONLY",
    "validate_only": "VALIDATE_ONLY",
    "retry failed": "RETRY_FAILED",
    "retry_failed": "RETRY_FAILED",
}

_DB_TO_RUN_TYPE = {
    "MIGRATE_AND_VALIDATE": "Migrated and validated",
    "VALIDATE_ONLY": "Validated only",
    "RETRY_FAILED": "Retry failed",
}


def _db_run_type_from_label(label: str | None) -> str:
    key = (label or "").strip().lower()
    return _RUN_TYPE_TO_DB.get(key, "MIGRATE_AND_VALIDATE")


def _label_from_db_run_type(db_val: str | None) -> str:
    return _DB_TO_RUN_TYPE.get((db_val or "").strip().upper(), "Migrated and validated")


def _parse_iso_utc(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    text_val = str(raw or "").strip()
    if text_val:
        if text_val.endswith("Z"):
            text_val = text_val[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text_val)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _compute_run_comparison(
    earlier: dict[str, Any],
    later: dict[str, Any],
    trend: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute per-table diff summary and chronological trend payload for two runs."""
    early_map = {r["table_name"]: r for r in earlier.get("results") or []}
    late_map = {r["table_name"]: r for r in later.get("results") or []}
    all_tables = list(dict.fromkeys([*early_map.keys(), *late_map.keys()]))

    table_diffs: list[dict[str, Any]] = []
    changed_count = 0
    improved_count = 0
    regressed_count = 0
    unchanged_count = 0

    for tbl in all_tables:
        e = early_map.get(tbl)
        l = late_map.get(tbl)
        e_cat = e["status_category"] if e else "missing"
        l_cat = l["status_category"] if l else "missing"
        e_rank = _CATEGORY_RANK.get(e_cat, 0)
        l_rank = _CATEGORY_RANK.get(l_cat, 0)

        if e_cat == l_cat:
            change = "unchanged"
            unchanged_count += 1
        elif l_rank > e_rank:
            change = "improved"
            improved_count += 1
            changed_count += 1
        elif l_rank < e_rank:
            change = "regressed"
            regressed_count += 1
            changed_count += 1
        else:
            change = "changed"
            changed_count += 1

        table_diffs.append(
            {
                "table_name": tbl,
                "earlier_status": e["status"] if e else "Not run",
                "earlier_category": e_cat,
                "later_status": l["status"] if l else "Not run",
                "later_category": l_cat,
                "earlier_source_rows": e["source_rows"] if e else None,
                "earlier_target_rows": e["target_rows"] if e else None,
                "later_source_rows": l["source_rows"] if l else None,
                "later_target_rows": l["target_rows"] if l else None,
                "change": change,
            }
        )

    same_pair = (
        earlier["source"]["db_type"] == later["source"]["db_type"]
        and earlier["source"]["database"].lower() == later["source"]["database"].lower()
        and earlier["target"]["db_type"] == later["target"]["db_type"]
        and earlier["target"]["database"].lower() == later["target"]["database"].lower()
    )

    return {
        "earlier_run": earlier,
        "later_run": later,
        "same_source_target": same_pair,
        "summary": {
            "total_tables": len(table_diffs),
            "changed": changed_count,
            "improved": improved_count,
            "regressed": regressed_count,
            "unchanged": unchanged_count,
        },
        "table_diffs": table_diffs,
        "trend": trend,
    }


def scrub_secrets(text: str, *secrets: str) -> str:
    """Remove any non-empty secrets (passwords, usernames) from text before storing."""
    cleaned = str(text or "")
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


class HistoryStore(ABC):
    """Abstract storage interface for persisting Mode 1 migration/validation history."""

    @abstractmethod
    def save_run(self, record: dict[str, Any]) -> str:
        """Persist a single Mode 1 run and its per-table outcomes."""

    @abstractmethod
    def list_runs(
        self,
        *,
        run_type: str | None = None,
        db_query: str | None = None,
        status_filter: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """List saved runs ordered newest-first with optional filtering."""

    @abstractmethod
    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Fetch a single saved run including per-table results."""

    @abstractmethod
    def delete_run(self, run_id: str) -> bool:
        """Delete one saved run by run_id. Returns True if a row was deleted."""

    @abstractmethod
    def clear_all(self) -> int:
        """Delete all saved runs. Returns number of runs removed."""

    @abstractmethod
    def compare_runs(self, run_id_a: str, run_id_b: str) -> dict[str, Any]:
        """Compare two saved runs and compute per-table status changes & trend."""


class SQLiteHistoryAdapter(HistoryStore):
    """Local SQLite-backed implementation of HistoryStore (stored in data/history.db)."""

    def __init__(self, db_path: str | Path = DEFAULT_HISTORY_DB_PATH) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        self._ensure_schema(conn)
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS history_runs (
                run_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                duration_seconds REAL NOT NULL DEFAULT 0.0,
                run_type TEXT NOT NULL,
                source_db_type TEXT NOT NULL,
                source_host TEXT NOT NULL DEFAULT '',
                source_port INTEGER,
                source_database TEXT NOT NULL DEFAULT '',
                target_db_type TEXT NOT NULL,
                target_host TEXT NOT NULL DEFAULT '',
                target_port INTEGER,
                target_database TEXT NOT NULL DEFAULT '',
                target_created_by_app INTEGER NOT NULL DEFAULT 0,
                same_server INTEGER NOT NULL DEFAULT 0,
                total_tables INTEGER NOT NULL DEFAULT 0,
                transferred_correctly INTEGER NOT NULL DEFAULT 0,
                partially_transferred INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                success_pct REAL NOT NULL DEFAULT 0.0,
                app_version TEXT NOT NULL DEFAULT '1.0.0',
                extra_target_tables_json TEXT NOT NULL DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS history_table_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                table_name TEXT NOT NULL,
                status TEXT NOT NULL,
                status_category TEXT NOT NULL,
                source_rows INTEGER NOT NULL DEFAULT 0,
                target_rows INTEGER NOT NULL DEFAULT 0,
                source_col_count INTEGER NOT NULL DEFAULT 0,
                target_col_count INTEGER NOT NULL DEFAULT 0,
                sample_checked INTEGER NOT NULL DEFAULT 0,
                sample_mismatches INTEGER NOT NULL DEFAULT 0,
                duration_seconds REAL,
                error_message TEXT NOT NULL DEFAULT '',
                column_diffs_json TEXT NOT NULL DEFAULT '[]',
                FOREIGN KEY (run_id) REFERENCES history_runs(run_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_history_runs_ended
                ON history_runs (ended_at DESC);
            CREATE INDEX IF NOT EXISTS idx_history_tables_run
                ON history_table_results (run_id);
            """
        )

    def save_run(self, record: dict[str, Any]) -> str:
        run_id = str(record["run_id"])
        started_at = str(record.get("started_at") or datetime.now(timezone.utc).isoformat())
        ended_at = str(record.get("ended_at") or started_at)
        duration_seconds = float(record.get("duration_seconds") or 0.0)
        run_type = str(record.get("run_type") or "Migrated and validated")

        src = record.get("source") or {}
        tgt = record.get("target") or {}
        summary = record.get("summary") or {}
        tables = list(record.get("results") or [])
        extra_tables = list(record.get("extra_target_tables") or [])

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO history_runs (
                    run_id, started_at, ended_at, duration_seconds, run_type,
                    source_db_type, source_host, source_port, source_database,
                    target_db_type, target_host, target_port, target_database,
                    target_created_by_app, same_server,
                    total_tables, transferred_correctly, partially_transferred, failed,
                    success_pct, app_version, extra_target_tables_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    started_at,
                    ended_at,
                    round(duration_seconds, 3),
                    run_type,
                    str(src.get("db_type") or ""),
                    str(src.get("host") or ""),
                    src.get("port"),
                    str(src.get("database") or ""),
                    str(tgt.get("db_type") or ""),
                    str(tgt.get("host") or ""),
                    tgt.get("port"),
                    str(tgt.get("database") or ""),
                    1 if tgt.get("created_by_app") else 0,
                    1 if record.get("same_server") else 0,
                    int(summary.get("total_tables") or len(tables)),
                    int(summary.get("transferred_correctly") or 0),
                    int(summary.get("partially_transferred") or 0),
                    int(summary.get("failed") or 0),
                    float(summary.get("success_pct") or 0.0),
                    str(record.get("app_version") or "1.0.0"),
                    json.dumps(extra_tables),
                ),
            )
            conn.execute("DELETE FROM history_table_results WHERE run_id = ?", (run_id,))
            for tbl in tables:
                col_diffs = tbl.get("column_diffs") or []
                conn.execute(
                    """
                    INSERT INTO history_table_results (
                        run_id, table_name, status, status_category,
                        source_rows, target_rows, source_col_count, target_col_count,
                        sample_checked, sample_mismatches, duration_seconds,
                        error_message, column_diffs_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        str(tbl.get("table_name") or ""),
                        str(tbl.get("status") or ""),
                        str(tbl.get("status_category") or "failed"),
                        int(tbl.get("source_rows") or 0),
                        int(tbl.get("target_rows") or 0),
                        int(tbl.get("source_col_count") or 0),
                        int(tbl.get("target_col_count") or 0),
                        int(tbl.get("sample_checked") or 0),
                        int(tbl.get("sample_mismatches") or 0),
                        tbl.get("duration_seconds"),
                        str(tbl.get("error_message") or tbl.get("error_notes") or ""),
                        json.dumps(col_diffs),
                    ),
                )
            conn.commit()
        return run_id

    @staticmethod
    def _row_to_summary(row: sqlite3.Row) -> dict[str, Any]:
        failed = int(row["failed"])
        partial = int(row["partially_transferred"])
        correct = int(row["transferred_correctly"])
        total = int(row["total_tables"])
        if total > 0 and failed == 0 and partial == 0:
            overall_status = "correct"
        elif failed > 0:
            overall_status = "failed"
        elif partial > 0:
            overall_status = "partial"
        else:
            overall_status = "correct"

        return {
            "run_id": row["run_id"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "duration_seconds": row["duration_seconds"],
            "run_type": row["run_type"],
            "source": {
                "db_type": row["source_db_type"],
                "host": row["source_host"],
                "port": row["source_port"],
                "database": row["source_database"],
            },
            "target": {
                "db_type": row["target_db_type"],
                "host": row["target_host"],
                "port": row["target_port"],
                "database": row["target_database"],
                "created_by_app": bool(row["target_created_by_app"]),
            },
            "same_server": bool(row["same_server"]),
            "overall_status": overall_status,
            "summary": {
                "total_tables": total,
                "transferred_correctly": correct,
                "partially_transferred": partial,
                "failed": failed,
                "success_pct": row["success_pct"],
            },
            "app_version": row["app_version"],
            "extra_target_tables": json.loads(row["extra_target_tables_json"] or "[]"),
        }

    def list_runs(
        self,
        *,
        run_type: str | None = None,
        db_query: str | None = None,
        status_filter: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if run_type and run_type.strip().lower() != "all":
            clauses.append("LOWER(run_type) = LOWER(?)")
            params.append(run_type.strip())

        if db_query and db_query.strip():
            pattern = f"%{db_query.strip().lower()}%"
            clauses.append(
                "(LOWER(source_database) LIKE ? OR LOWER(target_database) LIKE ? "
                "OR LOWER(source_db_type) LIKE ? OR LOWER(target_db_type) LIKE ?)"
            )
            params.extend([pattern, pattern, pattern, pattern])

        sf = (status_filter or "").strip().lower()
        if sf == "all_correct":
            clauses.append("failed = 0 AND partially_transferred = 0 AND total_tables > 0")
        elif sf == "has_failures":
            clauses.append("(failed > 0 OR partially_transferred > 0)")

        if date_from and date_from.strip():
            clauses.append("substr(ended_at, 1, 10) >= ?")
            params.append(date_from.strip()[:10])

        if date_to and date_to.strip():
            clauses.append("substr(ended_at, 1, 10) <= ?")
            params.append(date_to.strip()[:10])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM history_runs {where_sql} "
            "ORDER BY ended_at DESC, rowid DESC LIMIT ?"
        )
        params.append(int(limit))

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_summary(r) for r in rows]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM history_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            table_rows = conn.execute(
                "SELECT * FROM history_table_results WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()

        entry = self._row_to_summary(row)
        results: list[dict[str, Any]] = []
        for tr in table_rows:
            results.append(
                {
                    "table_name": tr["table_name"],
                    "status": tr["status"],
                    "status_category": tr["status_category"],
                    "source_rows": tr["source_rows"],
                    "target_rows": tr["target_rows"],
                    "source_col_count": tr["source_col_count"],
                    "target_col_count": tr["target_col_count"],
                    "sample_checked": tr["sample_checked"],
                    "sample_mismatches": tr["sample_mismatches"],
                    "duration_seconds": tr["duration_seconds"],
                    "error_message": tr["error_message"],
                    "error_notes": tr["error_message"],
                    "column_diffs": json.loads(tr["column_diffs_json"] or "[]"),
                    "demo_note": "",
                }
            )
        entry["results"] = results
        return entry

    def delete_run(self, run_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM history_runs WHERE run_id = ?", (run_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_all(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM history_runs")
            conn.commit()
            return cur.rowcount

    def compare_runs(self, run_id_a: str, run_id_b: str) -> dict[str, Any]:
        run_a = self.get_run(run_id_a)
        run_b = self.get_run(run_id_b)
        if run_a is None or run_b is None:
            missing = run_id_a if run_a is None else run_id_b
            raise KeyError(missing)

        # Order chronologically (earlier -> later)
        with self._connect() as conn:
            order_rows = conn.execute(
                "SELECT run_id, ended_at, rowid FROM history_runs WHERE run_id IN (?, ?) "
                "ORDER BY ended_at ASC, rowid ASC",
                (run_id_a, run_id_b),
            ).fetchall()

        if len(order_rows) == 2 and order_rows[0]["run_id"] == run_id_b:
            earlier, later = run_b, run_a
        else:
            earlier, later = run_a, run_b

        with self._connect() as conn:
            trend_rows = conn.execute(
                """
                SELECT run_id, ended_at, run_type, success_pct,
                       transferred_correctly, partially_transferred, failed, total_tables
                FROM history_runs
                WHERE source_db_type = ? AND LOWER(source_database) = LOWER(?)
                  AND target_db_type = ? AND LOWER(target_database) = LOWER(?)
                ORDER BY ended_at ASC, rowid ASC
                """,
                (
                    later["source"]["db_type"],
                    later["source"]["database"],
                    later["target"]["db_type"],
                    later["target"]["database"],
                ),
            ).fetchall()

        trend = [
            {
                "run_id": tr["run_id"],
                "ended_at": tr["ended_at"],
                "run_type": tr["run_type"],
                "success_pct": tr["success_pct"],
                "transferred_correctly": tr["transferred_correctly"],
                "partially_transferred": tr["partially_transferred"],
                "failed": tr["failed"],
                "total_tables": tr["total_tables"],
            }
            for tr in trend_rows
        ]
        return _compute_run_comparison(earlier, later, trend)


def _sanitize_history_table_entry(tbl: dict[str, Any]) -> dict[str, Any]:
    """Strip any secrets/SQL/row data from a Mode 1 table validation entry."""
    from audit.sanitizer import sanitize_error_message

    err_raw = str(tbl.get("error_message") or tbl.get("error_notes") or tbl.get("error_summary") or "")
    safe_err = sanitize_error_message(err_raw, max_length=400) or ""
    return {
        "table_name": str(tbl.get("table_name") or ""),
        "status": str(tbl.get("status") or ""),
        "status_category": str(tbl.get("status_category") or "failed"),
        "source_rows": int(tbl.get("source_rows") or 0),
        "target_rows": int(tbl.get("target_rows") or 0),
        "source_col_count": int(tbl.get("source_col_count") or 0),
        "target_col_count": int(tbl.get("target_col_count") or 0),
        "sample_checked": int(tbl.get("sample_checked") or 0),
        "sample_mismatches": int(tbl.get("sample_mismatches") or 0),
        "duration_seconds": tbl.get("duration_seconds"),
        "error_message": safe_err,
        "error_notes": safe_err,
        "column_diffs": [],
        "demo_note": "",
    }


def _migration_history_row_to_entry(row: Any, *, include_results: bool = False) -> dict[str, Any]:
    """Convert a PostgreSQL MigrationHistory row into the Mode 1 History payload."""
    total = int(getattr(row, "total_tables", 0) or 0)
    correct = int(getattr(row, "correct_tables", 0) or 0)
    partial = int(getattr(row, "partial_tables", 0) or 0)
    failed = int(getattr(row, "failed_tables", 0) or 0)
    success_pct = round((correct / total) * 100.0, 1) if total > 0 else 0.0

    row_status = str(getattr(row, "status", "") or "").upper()
    if row_status == "INTERRUPTED":
        overall_status = "failed"
    elif total > 0 and failed == 0 and partial == 0 and row_status == "SUCCESS":
        overall_status = "correct"
    elif failed > 0 or row_status == "FAILED":
        overall_status = "failed"
    elif partial > 0 or row_status == "PARTIAL":
        overall_status = "partial"
    else:
        overall_status = "correct"

    started_dt = getattr(row, "started_at", None)
    finished_dt = getattr(row, "finished_at", None) or started_dt
    dur_ms = getattr(row, "duration_ms", None)
    dur_sec = round(float(dur_ms) / 1000.0, 3) if dur_ms is not None else 0.0
    created_by_app = bool(getattr(row, "created_by_app", False))

    entry: dict[str, Any] = {
        "run_id": str(row.id),
        "started_at": started_dt.isoformat() if started_dt else "",
        "ended_at": finished_dt.isoformat() if finished_dt else "",
        "duration_seconds": dur_sec,
        "run_type": _label_from_db_run_type(row.run_type),
        "status": row_status,
        "error_summary": getattr(row, "error_summary", None),
        "source": {
            "db_type": row.source_db_type,
            "host": "",
            "port": None,
            "database": row.source_db_name,
        },
        "target": {
            "db_type": row.target_db_type,
            "host": "",
            "port": None,
            "database": row.target_db_name,
            "created_by_app": created_by_app,
        },
        "same_server": bool(row.same_server),
        "overall_status": overall_status,
        "summary": {
            "total_tables": total,
            "transferred_correctly": correct,
            "partially_transferred": partial,
            "failed": failed,
            "success_pct": success_pct,
        },
        "app_version": "1.0.0",
        "extra_target_tables": list(getattr(row, "extra_target_tables", None) or []),
    }
    if include_results:
        entry["results"] = [
            _sanitize_history_table_entry(t)
            for t in (getattr(row, "table_results", None) or [])
            if isinstance(t, dict)
        ]
    return entry


class PostgresHistoryAdapter(HistoryStore):
    """Per-user PostgreSQL-backed implementation of HistoryStore using migration_history."""

    def __init__(self, session_factory: Callable[[], Any], user_id: str | uuid.UUID) -> None:
        self.session_factory = session_factory
        self.user_uuid = user_id if isinstance(user_id, uuid.UUID) else uuid.UUID(str(user_id))

    def save_run(self, record: dict[str, Any]) -> str:
        from sqlalchemy import select
        from audit.sanitizer import sanitize_error_message
        from platform_db.models import MigrationHistory

        run_id_str = str(record["run_id"])
        try:
            run_uuid = uuid.UUID(run_id_str)
        except ValueError:
            run_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"dmv-history:{self.user_uuid}:{run_id_str}")
            run_id_str = str(run_uuid)

        started_dt = _parse_iso_utc(record.get("started_at"))
        ended_dt = _parse_iso_utc(record.get("ended_at") or started_dt)
        duration_ms = int(round(float(record.get("duration_seconds") or 0.0) * 1000))

        src = record.get("source") or {}
        tgt = record.get("target") or {}
        summary = record.get("summary") or {}
        raw_tables = [t for t in (record.get("results") or []) if isinstance(t, dict)]
        safe_tables = [_sanitize_history_table_entry(t) for t in raw_tables]
        extra_tables = [str(t) for t in (record.get("extra_target_tables") or [])]

        total_t = int(summary.get("total_tables") or len(safe_tables))
        correct_t = int(summary.get("transferred_correctly") or 0)
        partial_t = int(summary.get("partially_transferred") or 0)
        failed_t = int(summary.get("failed") or 0)
        rows_proc = sum(int(t.get("source_rows") or 0) for t in safe_tables)

        if failed_t == 0 and partial_t == 0:
            db_status = "SUCCESS"
        elif correct_t == 0 and partial_t == 0 and failed_t > 0:
            db_status = "FAILED"
        else:
            db_status = "PARTIAL"

        err_summary = sanitize_error_message(
            "; ".join(
                f"{t['table_name']}: {t['error_message']}"
                for t in safe_tables
                if t.get("error_message")
            )
            or None,
            max_length=500,
        )

        with self.session_factory() as db:
            try:
                existing = db.execute(
                    select(MigrationHistory).where(
                        MigrationHistory.id == run_uuid,
                        MigrationHistory.user_id == self.user_uuid,
                    )
                ).scalar_one_or_none()
                if existing is None:
                    existing = MigrationHistory(
                        id=run_uuid,
                        user_id=self.user_uuid,
                        run_type=_db_run_type_from_label(record.get("run_type")),
                        mode="MODE1",
                        source_db_type=str(src.get("db_type") or "")[:32],
                        target_db_type=str(tgt.get("db_type") or "")[:32],
                        source_db_name=str(src.get("database") or "")[:128],
                        target_db_name=str(tgt.get("database") or "")[:128],
                        same_server=bool(record.get("same_server")),
                        created_by_app=bool(tgt.get("created_by_app")),
                        status=db_status,
                        total_tables=total_t,
                        correct_tables=correct_t,
                        partial_tables=partial_t,
                        failed_tables=failed_t,
                        rows_processed=rows_proc,
                        started_at=started_dt,
                        finished_at=ended_dt,
                        duration_ms=duration_ms,
                        error_summary=err_summary,
                        extra_target_tables=extra_tables,
                        table_results=safe_tables,
                    )
                    db.add(existing)
                else:
                    existing.run_type = _db_run_type_from_label(record.get("run_type"))
                    existing.source_db_type = str(src.get("db_type") or "")[:32]
                    existing.target_db_type = str(tgt.get("db_type") or "")[:32]
                    existing.source_db_name = str(src.get("database") or "")[:128]
                    existing.target_db_name = str(tgt.get("database") or "")[:128]
                    existing.same_server = bool(record.get("same_server"))
                    existing.created_by_app = bool(tgt.get("created_by_app"))
                    existing.status = db_status
                    existing.total_tables = total_t
                    existing.correct_tables = correct_t
                    existing.partial_tables = partial_t
                    existing.failed_tables = failed_t
                    existing.rows_processed = rows_proc
                    existing.finished_at = ended_dt
                    existing.duration_ms = duration_ms
                    existing.error_summary = err_summary
                    existing.extra_target_tables = extra_tables
                    existing.table_results = safe_tables
                db.commit()
            except Exception:
                db.rollback()
                raise
        return run_id_str

    def list_runs(
        self,
        *,
        run_type: str | None = None,
        db_query: str | None = None,
        status_filter: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        from sqlalchemy import func, or_, select
        from platform_db.models import MigrationHistory

        with self.session_factory() as db:
            stmt = select(MigrationHistory).where(
                MigrationHistory.user_id == self.user_uuid,
                MigrationHistory.mode == "MODE1",
            )
            if run_type and run_type.strip().lower() != "all":
                stmt = stmt.where(MigrationHistory.run_type == _db_run_type_from_label(run_type))

            if db_query and db_query.strip():
                pat = f"%{db_query.strip().lower()}%"
                stmt = stmt.where(
                    or_(
                        func.lower(MigrationHistory.source_db_name).like(pat),
                        func.lower(MigrationHistory.target_db_name).like(pat),
                        func.lower(MigrationHistory.source_db_type).like(pat),
                        func.lower(MigrationHistory.target_db_type).like(pat),
                    )
                )

            sf = (status_filter or "").strip().lower()
            if sf == "all_correct":
                stmt = stmt.where(
                    MigrationHistory.failed_tables == 0,
                    MigrationHistory.partial_tables == 0,
                    MigrationHistory.total_tables > 0,
                    MigrationHistory.status == "SUCCESS",
                )
            elif sf == "has_failures":
                stmt = stmt.where(
                    or_(
                        MigrationHistory.failed_tables > 0,
                        MigrationHistory.partial_tables > 0,
                        MigrationHistory.status.in_(["FAILED", "PARTIAL", "INTERRUPTED"]),
                    )
                )

            if date_from and date_from.strip():
                d_from = _parse_iso_utc(date_from.strip()[:10] + "T00:00:00+00:00")
                stmt = stmt.where(func.coalesce(MigrationHistory.finished_at, MigrationHistory.started_at) >= d_from)
            if date_to and date_to.strip():
                d_to = _parse_iso_utc(date_to.strip()[:10] + "T23:59:59.999999+00:00")
                stmt = stmt.where(func.coalesce(MigrationHistory.finished_at, MigrationHistory.started_at) <= d_to)

            stmt = stmt.order_by(
                func.coalesce(MigrationHistory.finished_at, MigrationHistory.started_at).desc(),
                MigrationHistory.started_at.desc(),
            ).limit(int(limit))
            rows = db.execute(stmt).scalars().all()
            return [_migration_history_row_to_entry(r, include_results=False) for r in rows]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        from sqlalchemy import select
        from platform_db.models import MigrationHistory

        try:
            run_uuid = uuid.UUID(str(run_id))
        except ValueError:
            return None

        with self.session_factory() as db:
            row = db.execute(
                select(MigrationHistory).where(
                    MigrationHistory.id == run_uuid,
                    MigrationHistory.user_id == self.user_uuid,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            return _migration_history_row_to_entry(row, include_results=True)

    def delete_run(self, run_id: str) -> bool:
        from sqlalchemy import select
        from platform_db.models import MigrationHistory

        try:
            run_uuid = uuid.UUID(str(run_id))
        except ValueError:
            return False

        with self.session_factory() as db:
            try:
                row = db.execute(
                    select(MigrationHistory).where(
                        MigrationHistory.id == run_uuid,
                        MigrationHistory.user_id == self.user_uuid,
                        MigrationHistory.mode == "MODE1",
                    )
                ).scalar_one_or_none()
                if row is None:
                    return False
                db.delete(row)
                db.commit()
                return True
            except Exception:
                db.rollback()
                raise

    def clear_all(self) -> int:
        from sqlalchemy import delete
        from platform_db.models import MigrationHistory

        with self.session_factory() as db:
            try:
                res = db.execute(
                    delete(MigrationHistory).where(
                        MigrationHistory.user_id == self.user_uuid,
                        MigrationHistory.mode == "MODE1",
                    )
                )
                db.commit()
                return int(res.rowcount or 0)
            except Exception:
                db.rollback()
                raise

    def compare_runs(self, run_id_a: str, run_id_b: str) -> dict[str, Any]:
        from sqlalchemy import func, select
        from platform_db.models import MigrationHistory

        run_a = self.get_run(run_id_a)
        run_b = self.get_run(run_id_b)
        if run_a is None or run_b is None:
            missing = run_id_a if run_a is None else run_id_b
            raise KeyError(missing)

        a_dt = _parse_iso_utc(run_a.get("ended_at") or run_a.get("started_at"))
        b_dt = _parse_iso_utc(run_b.get("ended_at") or run_b.get("started_at"))
        earlier, later = (run_b, run_a) if b_dt < a_dt else (run_a, run_b)

        with self.session_factory() as db:
            rows = (
                db.execute(
                    select(MigrationHistory)
                    .where(
                        MigrationHistory.user_id == self.user_uuid,
                        MigrationHistory.mode == "MODE1",
                        MigrationHistory.source_db_type == later["source"]["db_type"],
                        func.lower(MigrationHistory.source_db_name) == later["source"]["database"].lower(),
                        MigrationHistory.target_db_type == later["target"]["db_type"],
                        func.lower(MigrationHistory.target_db_name) == later["target"]["database"].lower(),
                    )
                    .order_by(
                        func.coalesce(MigrationHistory.finished_at, MigrationHistory.started_at).asc()
                    )
                )
                .scalars()
                .all()
            )
            trend = []
            for r in rows:
                entry = _migration_history_row_to_entry(r, include_results=False)
                s = entry["summary"]
                trend.append(
                    {
                        "run_id": entry["run_id"],
                        "ended_at": entry["ended_at"],
                        "run_type": entry["run_type"],
                        "success_pct": s["success_pct"],
                        "transferred_correctly": s["transferred_correctly"],
                        "partially_transferred": s["partially_transferred"],
                        "failed": s["failed"],
                        "total_tables": s["total_tables"],
                    }
                )
        return _compute_run_comparison(earlier, later, trend)


def migrate_sqlite_history_to_postgres(
    db: Any,
    *,
    owner_user_id: uuid.UUID | str,
    sqlite_path: Path = DEFAULT_HISTORY_DB_PATH,
) -> dict[str, int]:
    """Safely migrate legacy local SQLite history.db rows into PostgreSQL migration_history.

    - Assigns imported rows to the designated owner account.
    - Strips hostnames, ports, credentials, and row data before writing.
    - Idempotent: existing UUIDs are skipped rather than duplicated or overwritten.
    """
    from sqlalchemy import select
    from audit.sanitizer import sanitize_error_message
    from platform_db.models import MigrationHistory

    src_path = Path(sqlite_path)
    if not src_path.exists():
        return {"imported": 0, "skipped": 0, "total": 0}

    owner_uuid = owner_user_id if isinstance(owner_user_id, uuid.UUID) else uuid.UUID(str(owner_user_id))
    sqlite_store = SQLiteHistoryAdapter(src_path)
    runs = sqlite_store.list_runs(limit=5000)
    if not runs:
        return {"imported": 0, "skipped": 0, "total": 0}

    imported = 0
    skipped = 0
    try:
        for summary_run in runs:
            raw_run_id = str(summary_run["run_id"])
            try:
                run_uuid = uuid.UUID(raw_run_id)
            except ValueError:
                run_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"dmv-legacy:{owner_uuid}:{raw_run_id}")

            exists = db.execute(
                select(MigrationHistory.id).where(MigrationHistory.id == run_uuid)
            ).scalar_one_or_none()
            if exists is not None:
                skipped += 1
                continue

            full_run = sqlite_store.get_run(raw_run_id) or summary_run
            raw_tables = [t for t in (full_run.get("results") or []) if isinstance(t, dict)]
            safe_tables = [_sanitize_history_table_entry(t) for t in raw_tables]
            s = full_run.get("summary") or {}
            total_t = int(s.get("total_tables") or len(safe_tables))
            correct_t = int(s.get("transferred_correctly") or 0)
            partial_t = int(s.get("partially_transferred") or 0)
            failed_t = int(s.get("failed") or 0)
            rows_proc = sum(int(t.get("source_rows") or 0) for t in safe_tables)

            if failed_t == 0 and partial_t == 0:
                status = "SUCCESS"
            elif correct_t == 0 and partial_t == 0 and failed_t > 0:
                status = "FAILED"
            else:
                status = "PARTIAL"

            err_summary = sanitize_error_message(
                "; ".join(
                    f"{t['table_name']}: {t['error_message']}"
                    for t in safe_tables
                    if t.get("error_message")
                )
                or None,
                max_length=500,
            )
            started_dt = _parse_iso_utc(full_run.get("started_at"))
            ended_dt = _parse_iso_utc(full_run.get("ended_at") or started_dt)
            dur_ms = int(round(float(full_run.get("duration_seconds") or 0.0) * 1000))

            row = MigrationHistory(
                id=run_uuid,
                user_id=owner_uuid,
                run_type=_db_run_type_from_label(full_run.get("run_type")),
                mode="MODE1",
                source_db_type=str((full_run.get("source") or {}).get("db_type") or "")[:32],
                target_db_type=str((full_run.get("target") or {}).get("db_type") or "")[:32],
                source_db_name=str((full_run.get("source") or {}).get("database") or "")[:128],
                target_db_name=str((full_run.get("target") or {}).get("database") or "")[:128],
                same_server=bool(full_run.get("same_server")),
                created_by_app=bool((full_run.get("target") or {}).get("created_by_app")),
                status=status,
                total_tables=total_t,
                correct_tables=correct_t,
                partial_tables=partial_t,
                failed_tables=failed_t,
                rows_processed=rows_proc,
                started_at=started_dt,
                finished_at=ended_dt,
                duration_ms=dur_ms,
                error_summary=err_summary,
                extra_target_tables=[str(x) for x in (full_run.get("extra_target_tables") or [])],
                table_results=safe_tables,
            )
            db.add(row)
            imported += 1
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {"imported": imported, "skipped": skipped, "total": len(runs)}
