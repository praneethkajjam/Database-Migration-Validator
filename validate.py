"""Post-migration validation engine comparing source and target tables."""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from adapters.base import DatabaseAdapter, TableSchema

logger = logging.getLogger(__name__)

STATUS_CORRECT = "✅ Transferred correctly"
STATUS_PARTIAL = "⚠️ Partially transferred"
STATUS_FAILED = "❌ Failed or missing on target"


@dataclass
class ColumnDiff:
    """Comparison details for a single column."""

    column_name: str
    in_source: bool
    in_target: bool
    source_type: str = ""
    target_type: str = ""
    null_count_source: int | None = None
    null_count_target: int | None = None
    aggregate_match: bool = True
    details: str = ""


@dataclass
class TableValidationResult:
    """Validation outcome for a single table."""

    table_name: str
    status: str
    source_rows: int = 0
    target_rows: int = 0
    source_col_count: int = 0
    target_col_count: int = 0
    schema_match: bool = True
    aggregates_match: bool = True
    sample_checked: int = 0
    sample_mismatches: int = 0
    error_message: str = ""
    column_diffs: list[ColumnDiff] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_value(val: Any) -> Any:
    """Normalize values across dialects for fair field-by-field comparison."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, float):
        if math.isnan(val):
            return "NaN"
        return round(val, 6)
    if isinstance(val, (bytes, bytearray, memoryview)):
        return bytes(val)
    if isinstance(val, datetime):
        return val.replace(tzinfo=None, microsecond=(val.microsecond // 1000) * 1000).isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, time):
        return val.replace(microsecond=0).isoformat()
    if isinstance(val, str):
        return val.rstrip()
    return str(val).rstrip()


def values_equal(src_val: Any, tgt_val: Any) -> bool:
    """Compare two values after cross-dialect type normalization."""
    if src_val is None and tgt_val is None:
        return True
    if src_val is None or tgt_val is None:
        return False

    # Handle boolean <-> integer (1/True, 0/False)
    if isinstance(src_val, bool) or isinstance(tgt_val, bool):
        if src_val in (True, 1, "1", "true", "True") and tgt_val in (
            True,
            1,
            "1",
            "true",
            "True",
        ):
            return True
        if src_val in (False, 0, "0", "false", "False") and tgt_val in (
            False,
            0,
            "0",
            "false",
            "False",
        ):
            return True

    n_src = normalize_value(src_val)
    n_tgt = normalize_value(tgt_val)

    if isinstance(n_src, float) and isinstance(n_tgt, float):
        return math.isclose(n_src, n_tgt, rel_tol=1e-5, abs_tol=1e-6)

    return n_src == n_tgt


class MigrationValidator:
    """Validates migrated tables by comparing counts, schemas, aggregates, and samples."""

    def __init__(
        self,
        source: DatabaseAdapter,
        target: DatabaseAdapter,
        sample_size: int = 100,
    ) -> None:
        self.source = source
        self.target = target
        self.sample_size = sample_size

    def validate_table(self, table_name: str) -> TableValidationResult:
        """Run full validation checks on a single table."""
        try:
            if not self.target.table_exists(table_name):
                src_rows = self.source.count_rows(table_name)
                src_schema = self.source.get_schema(table_name)
                return TableValidationResult(
                    table_name=table_name,
                    status=STATUS_FAILED,
                    source_rows=src_rows,
                    target_rows=0,
                    source_col_count=len(src_schema.columns),
                    target_col_count=0,
                    schema_match=False,
                    error_message="Table does not exist on target database.",
                )

            src_schema = self.source.get_schema(table_name)
            tgt_schema = self.target.get_schema(table_name)
            src_rows = self.source.count_rows(table_name)
            tgt_rows = self.target.count_rows(table_name)

            col_diffs, schema_match, aggs_match = self._compare_columns_and_aggregates(
                table_name, src_schema, tgt_schema
            )
            sample_checked, sample_mismatches = self._compare_sample_rows(
                table_name, src_schema
            )

            issues: list[str] = []
            if src_rows != tgt_rows:
                issues.append(f"Row count mismatch (source={src_rows}, target={tgt_rows})")
            if not schema_match:
                issues.append("Column schema mismatch")
            if not aggs_match:
                issues.append("Column aggregate/checksum mismatch")
            if sample_mismatches > 0:
                issues.append(
                    f"{sample_mismatches}/{sample_checked} sampled rows had field mismatches"
                )

            if not issues:
                status = STATUS_CORRECT
            elif tgt_rows == 0 and src_rows > 0:
                status = STATUS_FAILED
            else:
                status = STATUS_PARTIAL

            return TableValidationResult(
                table_name=table_name,
                status=status,
                source_rows=src_rows,
                target_rows=tgt_rows,
                source_col_count=len(src_schema.columns),
                target_col_count=len(tgt_schema.columns),
                schema_match=schema_match,
                aggregates_match=aggs_match,
                sample_checked=sample_checked,
                sample_mismatches=sample_mismatches,
                error_message="; ".join(issues),
                column_diffs=col_diffs,
            )
        except Exception as exc:
            logger.exception("Validation failed for table %s", table_name)
            return TableValidationResult(
                table_name=table_name,
                status=STATUS_FAILED,
                error_message=str(exc),
            )

    def _compare_columns_and_aggregates(
        self,
        table_name: str,
        src_schema: TableSchema,
        tgt_schema: TableSchema,
    ) -> tuple[list[ColumnDiff], bool, bool]:
        src_cols = {c.name.lower(): c for c in src_schema.columns}
        tgt_cols = {c.name.lower(): c for c in tgt_schema.columns}
        all_col_keys = list(dict.fromkeys(list(src_cols.keys()) + list(tgt_cols.keys())))

        src_aggs = self.source.get_column_aggregates(table_name, src_schema.columns)
        tgt_aggs = self.target.get_column_aggregates(table_name, tgt_schema.columns)

        diffs: list[ColumnDiff] = []
        schema_match = len(src_schema.columns) == len(tgt_schema.columns)
        aggs_match = True

        for key in all_col_keys:
            sc = src_cols.get(key)
            tc = tgt_cols.get(key)
            if sc is None or tc is None:
                schema_match = False
                diffs.append(
                    ColumnDiff(
                        column_name=(sc or tc).name,  # type: ignore[union-attr]
                        in_source=sc is not None,
                        in_target=tc is not None,
                        source_type=sc.native_type if sc else "",
                        target_type=tc.native_type if tc else "",
                        aggregate_match=False,
                        details="Missing on source or target",
                    )
                )
                continue

            sa = src_aggs.get(key, {})
            ta = tgt_aggs.get(key, {})
            col_ok = True
            detail_parts: list[str] = []

            if sa.get("null_count") != ta.get("null_count"):
                col_ok = False
                detail_parts.append(
                    f"NULLs: {sa.get('null_count')} vs {ta.get('null_count')}"
                )

            if "sum" in sa and "sum" in ta:
                for metric in ("sum", "min", "max"):
                    sv, tv = sa.get(metric), ta.get(metric)
                    if sv is None and tv is None:
                        continue
                    if sv is None or tv is None or not math.isclose(
                        float(sv), float(tv), rel_tol=1e-4, abs_tol=1e-4
                    ):
                        col_ok = False
                        detail_parts.append(f"{metric.upper()}: {sv} vs {tv}")

            if "text_hash" in sa and "text_hash" in ta:
                if sa["text_hash"] != ta["text_hash"]:
                    col_ok = False
                    detail_parts.append("Text hash mismatch")

            if not col_ok:
                aggs_match = False

            diffs.append(
                ColumnDiff(
                    column_name=sc.name,
                    in_source=True,
                    in_target=True,
                    source_type=sc.native_type,
                    target_type=tc.native_type,
                    null_count_source=sa.get("null_count"),
                    null_count_target=ta.get("null_count"),
                    aggregate_match=col_ok,
                    details="; ".join(detail_parts) if detail_parts else "OK",
                )
            )

        return diffs, schema_match, aggs_match

    def _compare_sample_rows(
        self, table_name: str, src_schema: TableSchema
    ) -> tuple[int, int]:
        order_cols = src_schema.primary_keys or [
            c.name for c in src_schema.columns[:1]
        ]
        src_sample = self.source.fetch_sample_rows(
            table_name, limit=self.sample_size, order_by_cols=order_cols
        )
        tgt_sample = self.target.fetch_sample_rows(
            table_name, limit=self.sample_size, order_by_cols=order_cols
        )

        if not src_sample and not tgt_sample:
            return 0, 0

        checked = max(len(src_sample), len(tgt_sample))
        mismatches = abs(len(src_sample) - len(tgt_sample))

        for s_row, t_row in zip(src_sample, tgt_sample):
            s_lower = {k.lower(): v for k, v in s_row.items()}
            t_lower = {k.lower(): v for k, v in t_row.items()}
            for col_key, s_val in s_lower.items():
                if col_key not in t_lower or not values_equal(s_val, t_lower[col_key]):
                    mismatches += 1
                    break

        return checked, mismatches

    def validate_all(
        self, table_names: list[str] | None = None
    ) -> list[TableValidationResult]:
        """Validate all (or selected) tables from the source database."""
        self.source.connect()
        self.target.connect()
        tables = table_names if table_names is not None else self.source.list_tables()
        return [self.validate_table(t) for t in tables]
