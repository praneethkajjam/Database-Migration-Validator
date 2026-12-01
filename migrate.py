"""Database migration engine: schema reflection, FK ordering, batch copy, and logging."""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import Column, DateTime, Float, Integer, MetaData, String, Table, Text

from adapters.base import DatabaseAdapter, TableSchema
from type_mapper import TypeMapper

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str, str], None]


@dataclass
class TableMigrationResult:
    """Result record for a single table migration."""

    table_name: str
    status: str  # "SUCCESS", "FAILED", "SKIPPED"
    error_message: str = ""
    rows_read: int = 0
    rows_written: int = 0
    duration_seconds: float = 0.0
    started_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class MigrationEngine:
    """Orchestrates schema conversion and data transfer between two DatabaseAdapters."""

    def __init__(
        self,
        source: DatabaseAdapter,
        target: DatabaseAdapter,
        batch_size: int = 1000,
        results_path: str | Path = "migration_results.json",
    ) -> None:
        self.source = source
        self.target = target
        self.batch_size = batch_size
        self.results_path = Path(results_path)

    @staticmethod
    def topological_sort_tables(schemas: dict[str, TableSchema]) -> list[str]:
        """Sort tables in foreign-key dependency order (parents before children).

        Falls back gracefully if there are circular foreign-key references.
        """
        in_degree: dict[str, int] = {name: 0 for name in schemas}
        dependents: dict[str, list[str]] = defaultdict(list)
        lower_to_actual = {name.lower(): name for name in schemas}

        for table_name, schema in schemas.items():
            seen_refs: set[str] = set()
            for fk in schema.foreign_keys:
                ref_actual = lower_to_actual.get(fk.referred_table.lower())
                if (
                    ref_actual
                    and ref_actual != table_name
                    and ref_actual not in seen_refs
                ):
                    seen_refs.add(ref_actual)
                    dependents[ref_actual].append(table_name)
                    in_degree[table_name] += 1

        queue: deque[str] = deque(
            sorted(name for name, deg in in_degree.items() if deg == 0)
        )
        ordered: list[str] = []

        while queue:
            current = queue.popleft()
            ordered.append(current)
            for child in sorted(dependents[current]):
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    queue.append(child)

        # Append any remaining tables involved in FK cycles
        if len(ordered) < len(schemas):
            remaining = [name for name in schemas if name not in ordered]
            logger.warning(
                "Circular FK dependencies detected among tables: %s", remaining
            )
            ordered.extend(sorted(remaining))

        return ordered

    def _annotate_neutral_types(self, schema: TableSchema) -> TableSchema:
        for col in schema.columns:
            neutral, params = TypeMapper.to_neutral(
                col.native_type,
                source_dialect=self.source.dialect_name,
                length=col.length,
                precision=col.precision,
                scale=col.scale,
            )
            col.neutral_type = neutral.value
            col.length = params.get("length")
            col.precision = params.get("precision")
            col.scale = params.get("scale")
        return schema

    def _ensure_migration_log_table(self) -> Table | None:
        """Create the migration_log table on the target database if supported."""
        engine = getattr(self.target, "engine", None)
        if engine is None:
            return None
        metadata = MetaData()
        log_table = Table(
            self.target.normalize_identifier("migration_log"),
            metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("table_name", String(255), nullable=False),
            Column("status", String(32), nullable=False),
            Column("error_message", Text, nullable=True),
            Column("rows_read", Integer, nullable=False, default=0),
            Column("rows_written", Integer, nullable=False, default=0),
            Column("duration_seconds", Float, nullable=False, default=0.0),
            Column("started_at", DateTime, nullable=False),
        )
        log_table.create(engine, checkfirst=True)
        return log_table

    def _save_results_to_target(self, results: list[TableMigrationResult]) -> None:
        try:
            log_table = self._ensure_migration_log_table()
            engine = getattr(self.target, "engine", None)
            if log_table is None or engine is None or not results:
                return
            payload = [
                {
                    "table_name": r.table_name,
                    "status": r.status,
                    "error_message": r.error_message[:4000] if r.error_message else None,
                    "rows_read": r.rows_read,
                    "rows_written": r.rows_written,
                    "duration_seconds": r.duration_seconds,
                    "started_at": datetime.fromisoformat(r.started_at),
                }
                for r in results
            ]
            with engine.begin() as conn:
                conn.execute(log_table.insert(), payload)
        except Exception as exc:
            logger.warning("Failed to write migration_log on target: %s", exc)

    def _save_results_json(self, results: list[TableMigrationResult]) -> None:
        data = {
            "source_dialect": self.source.dialect_name,
            "target_dialect": self.target.dialect_name,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "results": [asdict(r) for r in results],
        }
        self.results_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def load_failed_tables_from_results(self) -> list[str]:
        """Return table names that had status == 'FAILED' in the last results file."""
        if not self.results_path.exists():
            return []
        try:
            data = json.loads(self.results_path.read_text(encoding="utf-8"))
            return [
                r["table_name"]
                for r in data.get("results", [])
                if r.get("status") == "FAILED"
            ]
        except Exception as exc:
            logger.warning("Could not read %s: %s", self.results_path, exc)
            return []

    def migrate(
        self,
        selected_tables: list[str] | None = None,
        retry_failed_only: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> list[TableMigrationResult]:
        """Run migration from source to target for selected or failed tables."""
        self.source.connect()
        self.target.connect()

        all_tables = self.source.list_tables()
        if retry_failed_only:
            failed = set(self.load_failed_tables_from_results())
            tables_to_migrate = [t for t in all_tables if t in failed]
        elif selected_tables is not None:
            selected_lower = {t.lower() for t in selected_tables}
            tables_to_migrate = [t for t in all_tables if t.lower() in selected_lower]
        else:
            tables_to_migrate = list(all_tables)

        schemas: dict[str, TableSchema] = {}
        for t in tables_to_migrate:
            try:
                schema = self.source.get_schema(t)
                schemas[t] = self._annotate_neutral_types(schema)
            except Exception as exc:
                logger.exception("Failed to inspect schema for %s", t)
                schemas[t] = TableSchema(name=t, columns=[])

        ordered_tables = self.topological_sort_tables(schemas)
        results: list[TableMigrationResult] = []
        total = len(ordered_tables)

        for idx, table_name in enumerate(ordered_tables):
            if progress_callback:
                progress_callback(idx, total, table_name, "STARTING")

            start_perf = time.perf_counter()
            rows_read = 0
            rows_written = 0
            schema = schemas[table_name]

            try:
                if not schema.columns:
                    raise RuntimeError(
                        f"Could not inspect columns for source table '{table_name}'"
                    )

                self.target.create_table(schema, include_foreign_keys=True)

                for batch in self.source.read_batches(
                    table_name, batch_size=self.batch_size
                ):
                    rows_read += len(batch)
                    written = self.target.write_batch(table_name, batch)
                    rows_written += written

                duration = round(time.perf_counter() - start_perf, 4)
                res = TableMigrationResult(
                    table_name=table_name,
                    status="SUCCESS",
                    rows_read=rows_read,
                    rows_written=rows_written,
                    duration_seconds=duration,
                )
                logger.info(
                    "Migrated %s: %d rows in %.3fs", table_name, rows_written, duration
                )
            except Exception as exc:
                duration = round(time.perf_counter() - start_perf, 4)
                logger.error("Failed migrating %s: %s", table_name, exc)
                res = TableMigrationResult(
                    table_name=table_name,
                    status="FAILED",
                    error_message=str(exc),
                    rows_read=rows_read,
                    rows_written=rows_written,
                    duration_seconds=duration,
                )

            results.append(res)
            if progress_callback:
                progress_callback(idx + 1, total, table_name, res.status)

        self._save_results_json(results)
        self._save_results_to_target(results)
        return results
