"""Abstract base classes, schemas, and shared SQLAlchemy adapter logic."""

from __future__ import annotations

import hashlib
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterator

from sqlalchemy import (
    Column,
    Engine,
    ForeignKeyConstraint,
    Index,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    create_engine,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

logger = logging.getLogger(__name__)


@dataclass
class ConnectionConfig:
    """Database connection configuration loaded from UI or environment."""

    db_type: str
    host: str = "localhost"
    port: int | None = None
    user: str = ""
    password: str = ""
    database: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ColumnSchema:
    """Metadata describing a single table column."""

    name: str
    native_type: str
    length: int | None = None
    precision: int | None = None
    scale: int | None = None
    nullable: bool = True
    default: str | None = None
    is_primary_key: bool = False
    autoincrement: bool = False
    neutral_type: str | None = None


@dataclass
class ForeignKeySchema:
    """Metadata describing a foreign key constraint."""

    name: str | None
    constrained_columns: list[str]
    referred_table: str
    referred_columns: list[str]
    ondelete: str | None = None
    onupdate: str | None = None


@dataclass
class IndexSchema:
    """Metadata describing a table index."""

    name: str | None
    column_names: list[str]
    unique: bool = False


@dataclass
class TableSchema:
    """Full structural schema for a database table."""

    name: str
    columns: list[ColumnSchema]
    primary_keys: list[str] = field(default_factory=list)
    foreign_keys: list[ForeignKeySchema] = field(default_factory=list)
    indexes: list[IndexSchema] = field(default_factory=list)


class DatabaseAdapter(ABC):
    """Abstract base class for pluggable database adapters."""

    dialect_name: str = "generic"
    default_port: int | None = None
    case_sensitivity: str = "preserving"  # "lower", "upper", "preserving"

    def __init__(self, config: ConnectionConfig) -> None:
        self.config = config
        self.engine: Engine | None = None

    def __enter__(self) -> DatabaseAdapter:
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.disconnect()

    @abstractmethod
    def connect(self) -> None:
        """Establish a connection/engine to the database."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close the database connection/engine."""

    @abstractmethod
    def test_connection(self) -> tuple[bool, str]:
        """Verify connectivity and return (success, message)."""

    @abstractmethod
    def list_tables(self) -> list[str]:
        """Return a list of user table names in the connected database."""

    @abstractmethod
    def get_schema(self, table_name: str) -> TableSchema:
        """Inspect and return the full TableSchema for a table."""

    @abstractmethod
    def read_batches(
        self, table_name: str, batch_size: int = 1000
    ) -> Iterator[list[dict[str, Any]]]:
        """Yield rows from table_name as lists of dicts in batches."""

    @abstractmethod
    def write_batch(
        self,
        table_name: str,
        rows: list[dict[str, Any]],
        columns: list[str] | None = None,
    ) -> int:
        """Insert a batch of rows into table_name and return rows written."""

    @abstractmethod
    def create_table(
        self,
        schema: TableSchema,
        target_columns: list[ColumnSchema] | None = None,
        include_foreign_keys: bool = True,
    ) -> None:
        """Create a table on the target database from a TableSchema."""

    @abstractmethod
    def count_rows(self, table_name: str) -> int:
        """Return the total number of rows in table_name."""

    def table_exists(self, table_name: str) -> bool:
        """Check whether a table exists (case-insensitive fallback)."""
        tables = self.list_tables()
        if table_name in tables:
            return True
        lower_map = {t.lower(): t for t in tables}
        return table_name.lower() in lower_map

    def resolve_table_name(self, table_name: str) -> str:
        """Resolve a table name matching the dialect's casing."""
        tables = self.list_tables()
        if table_name in tables:
            return table_name
        lower_map = {t.lower(): t for t in tables}
        return lower_map.get(table_name.lower(), self.normalize_identifier(table_name))

    def normalize_identifier(self, identifier: str) -> str:
        """Normalize an identifier according to the dialect's case rules."""
        if self.case_sensitivity == "lower":
            return identifier.lower()
        if self.case_sensitivity == "upper":
            return identifier.upper()
        return identifier

    def quote_identifier(self, identifier: str) -> str:
        """Quote an identifier safely for raw SQL statements."""
        escaped = identifier.replace('"', '""')
        return f'"{escaped}"'


class SQLAlchemyBaseAdapter(DatabaseAdapter):
    """Shared SQLAlchemy 2.x implementation for relational database adapters."""

    driver_name: str = ""
    exclude_tables: set[str] = {"migration_log"}

    def _build_url(self) -> URL | str:
        port = self.config.port or self.default_port
        return URL.create(
            drivername=self.driver_name,
            username=self.config.user or None,
            password=self.config.password or None,
            host=self.config.host or "localhost",
            port=port,
            database=self.config.database or None,
        )

    def _engine_kwargs(self) -> dict[str, Any]:
        return {"poolclass": NullPool, "future": True}

    def connect(self) -> None:
        if self.engine is not None:
            return
        from adapters.ssrf import validate_database_target

        resolved = validate_database_target(self.config)
        url = self._build_url()
        kwargs = self._engine_kwargs()
        if resolved is not None and isinstance(url, URL):
            dialect = (self.dialect_name or "").strip().lower()
            if dialect in {"postgres", "postgresql"}:
                connect_args = dict(kwargs.get("connect_args") or {})
                connect_args["hostaddr"] = resolved.pinned_ip
                kwargs["connect_args"] = connect_args
            else:
                pinned_host = (
                    f"{resolved.pinned_ip}\\{resolved.instance_name}"
                    if resolved.instance_name
                    else resolved.pinned_ip
                )
                url = url.set(host=pinned_host)
        self.engine = create_engine(url, **kwargs)
        logger.info("Connected %s adapter to %s", self.dialect_name, self.config.database)

    def disconnect(self) -> None:
        if self.engine is not None:
            try:
                self.engine.dispose()
            finally:
                self.engine = None
            logger.info("Disconnected %s adapter", self.dialect_name)

    def _ensure_engine(self) -> Engine:
        if self.engine is None:
            self.connect()
        assert self.engine is not None
        return self.engine

    def test_connection(self) -> tuple[bool, str]:
        try:
            engine = self._ensure_engine()
            with engine.connect() as conn:
                conn.execute(text(self._health_query()))
            return True, f"Connected to {self.dialect_name} ({self.config.database})"
        except Exception as exc:
            from adapters.ssrf import SSRFBlockedError

            if isinstance(exc, SSRFBlockedError):
                return False, str(exc)
            msg = str(exc)
            for secret in (self.config.password, self.config.user):
                if secret:
                    msg = msg.replace(secret, "***")
            logger.warning("Connection test failed for %s: %s", self.dialect_name, msg)
            return False, msg

    def _health_query(self) -> str:
        return "SELECT 1"

    def table_exists(self, table_name: str) -> bool:
        """Check whether a table exists on the database (case-insensitive fallback)."""
        engine = self._ensure_engine()
        inspector = inspect(engine)
        if inspector.has_table(table_name):
            return True
        all_names = inspector.get_table_names()
        return any(t.lower() == table_name.lower() for t in all_names)

    def list_tables(self) -> list[str]:
        engine = self._ensure_engine()
        inspector = inspect(engine)
        tables = inspector.get_table_names()
        return [t for t in tables if t.lower() not in self.exclude_tables]

    def get_schema(self, table_name: str) -> TableSchema:
        engine = self._ensure_engine()
        resolved = self.resolve_table_name(table_name)
        inspector = inspect(engine)

        pk_info = inspector.get_pk_constraint(resolved)
        pk_cols = list(pk_info.get("constrained_columns") or [])
        pk_set = {c.lower() for c in pk_cols}

        raw_cols = inspector.get_columns(resolved)
        columns: list[ColumnSchema] = []
        for col in raw_cols:
            col_type = col["type"]
            native_type = str(col_type)
            length = getattr(col_type, "length", None)
            precision = getattr(col_type, "precision", None)
            scale = getattr(col_type, "scale", None)
            default_val = col.get("default")
            columns.append(
                ColumnSchema(
                    name=col["name"],
                    native_type=native_type,
                    length=length,
                    precision=precision,
                    scale=scale,
                    nullable=bool(col.get("nullable", True)),
                    default=str(default_val) if default_val is not None else None,
                    is_primary_key=col["name"].lower() in pk_set,
                    autoincrement=bool(col.get("autoincrement", False)),
                )
            )

        raw_fks = inspector.get_foreign_keys(resolved)
        fks = [
            ForeignKeySchema(
                name=fk.get("name"),
                constrained_columns=list(fk.get("constrained_columns") or []),
                referred_table=fk["referred_table"],
                referred_columns=list(fk.get("referred_columns") or []),
                ondelete=(fk.get("options") or {}).get("ondelete"),
                onupdate=(fk.get("options") or {}).get("onupdate"),
            )
            for fk in raw_fks
            if fk.get("referred_table")
        ]

        raw_indexes = inspector.get_indexes(resolved)
        indexes = [
            IndexSchema(
                name=idx.get("name"),
                column_names=list(idx.get("column_names") or []),
                unique=bool(idx.get("unique", False)),
            )
            for idx in raw_indexes
            if idx.get("column_names")
        ]

        return TableSchema(
            name=resolved,
            columns=columns,
            primary_keys=pk_cols,
            foreign_keys=fks,
            indexes=indexes,
        )

    def _reflect_table(self, table_name: str) -> Table:
        engine = self._ensure_engine()
        resolved = self.resolve_table_name(table_name)
        metadata = MetaData()
        return Table(resolved, metadata, autoload_with=engine)

    def read_batches(
        self, table_name: str, batch_size: int = 1000
    ) -> Iterator[list[dict[str, Any]]]:
        engine = self._ensure_engine()
        table = self._reflect_table(table_name)
        stmt = select(table)
        with engine.connect() as conn:
            result = conn.execution_options(stream_results=True).execute(stmt)
            while True:
                chunk = result.mappings().fetchmany(batch_size)
                if not chunk:
                    break
                yield [dict(row) for row in chunk]

    def write_batch(
        self,
        table_name: str,
        rows: list[dict[str, Any]],
        columns: list[str] | None = None,
    ) -> int:
        if not rows:
            return 0
        engine = self._ensure_engine()
        table = self._reflect_table(table_name)

        # Map incoming row keys case-insensitively to target table columns
        target_col_map = {c.name.lower(): c.name for c in table.columns}
        normalized_rows: list[dict[str, Any]] = []
        for row in rows:
            mapped: dict[str, Any] = {}
            for k, v in row.items():
                target_key = target_col_map.get(k.lower())
                if target_key is not None:
                    mapped[target_key] = v
            normalized_rows.append(mapped)

        with engine.begin() as conn:
            conn.execute(table.insert(), normalized_rows)
        return len(normalized_rows)

    def create_table(
        self,
        schema: TableSchema,
        target_columns: list[ColumnSchema] | None = None,
        include_foreign_keys: bool = True,
    ) -> None:
        from type_mapper import TypeMapper

        engine = self._ensure_engine()
        metadata = MetaData()
        cols_to_use = target_columns or schema.columns
        target_table_name = self.normalize_identifier(schema.name)

        sa_columns: list[Column[Any]] = []
        col_name_map: dict[str, str] = {}
        for col in cols_to_use:
            norm_col = self.normalize_identifier(col.name)
            col_name_map[col.name.lower()] = norm_col
            sa_type = TypeMapper.to_sqlalchemy_type_from_column(
                col, target_dialect=self.dialect_name
            )
            sa_columns.append(
                Column(
                    norm_col,
                    sa_type,
                    nullable=col.nullable if not col.is_primary_key else False,
                    primary_key=False,
                    autoincrement=col.autoincrement if col.is_primary_key else False,
                )
            )

        constraints: list[Any] = []
        if schema.primary_keys:
            pk_cols = [
                col_name_map[pk.lower()]
                for pk in schema.primary_keys
                if pk.lower() in col_name_map
            ]
            if pk_cols:
                constraints.append(PrimaryKeyConstraint(*pk_cols))

        if include_foreign_keys and schema.foreign_keys:
            for fk in schema.foreign_keys:
                local_cols = [
                    col_name_map[c.lower()]
                    for c in fk.constrained_columns
                    if c.lower() in col_name_map
                ]
                ref_table = self.normalize_identifier(fk.referred_table)
                ref_cols = [self.normalize_identifier(c) for c in fk.referred_columns]
                if local_cols and ref_cols and self.table_exists(ref_table):
                    actual_ref = self.resolve_table_name(ref_table)
                    if actual_ref not in metadata.tables:
                        Table(actual_ref, metadata, autoload_with=engine)
                    constraints.append(
                        ForeignKeyConstraint(
                            local_cols,
                            [f"{actual_ref}.{rc}" for rc in ref_cols],
                            ondelete=fk.ondelete,
                            onupdate=fk.onupdate,
                        )
                    )

        table = Table(target_table_name, metadata, *sa_columns, *constraints)

        if self.table_exists(target_table_name):
            table.drop(engine, checkfirst=True)
        table.create(engine, checkfirst=True)

        # Create non-PK indexes
        pk_set = {pk.lower() for pk in schema.primary_keys}
        for idx_i, idx in enumerate(schema.indexes):
            idx_cols = [
                col_name_map[c.lower()]
                for c in idx.column_names
                if c.lower() in col_name_map
            ]
            if not idx_cols:
                continue
            if set(c.lower() for c in idx_cols) == pk_set:
                continue
            idx_name = self.normalize_identifier(
                f"idx_{target_table_name}_{idx_i}"
            )[:60]
            try:
                sa_idx = Index(
                    idx_name,
                    *[table.c[c] for c in idx_cols],
                    unique=idx.unique,
                )
                sa_idx.create(engine, checkfirst=True)
            except Exception as exc:
                logger.warning(
                    "Could not create index %s on %s: %s",
                    idx_name,
                    target_table_name,
                    exc,
                )

    def count_rows(self, table_name: str) -> int:
        engine = self._ensure_engine()
        table = self._reflect_table(table_name)
        stmt = select(func.count()).select_from(table)
        with engine.connect() as conn:
            val = conn.execute(stmt).scalar_one()
        return int(val)

    def drop_table(self, table_name: str) -> None:
        engine = self._ensure_engine()
        if not self.table_exists(table_name):
            return
        table = self._reflect_table(table_name)
        table.drop(engine, checkfirst=True)

    def fetch_sample_rows(
        self, table_name: str, limit: int = 100, order_by_cols: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """Fetch up to `limit` rows, deterministically ordered when possible."""
        engine = self._ensure_engine()
        table = self._reflect_table(table_name)
        stmt = select(table)
        if order_by_cols:
            col_map = {c.name.lower(): c for c in table.columns}
            order_cols = [col_map[c.lower()] for c in order_by_cols if c.lower() in col_map]
            if order_cols:
                stmt = stmt.order_by(*order_cols)
        stmt = stmt.limit(limit)
        with engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]

    def get_column_aggregates(
        self, table_name: str, columns: list[ColumnSchema]
    ) -> dict[str, dict[str, Any]]:
        """Compute NULL counts, numeric SUM/MIN/MAX, and text hashes per column."""
        from type_mapper import NeutralType, TypeMapper

        engine = self._ensure_engine()
        table = self._reflect_table(table_name)
        col_map = {c.name.lower(): c for c in table.columns}
        results: dict[str, dict[str, Any]] = {}

        numeric_types = {
            NeutralType.INTEGER,
            NeutralType.BIGINT,
            NeutralType.SMALLINT,
            NeutralType.TINYINT,
            NeutralType.FLOAT,
            NeutralType.DOUBLE,
            NeutralType.DECIMAL,
        }
        text_types = {NeutralType.CHAR, NeutralType.VARCHAR, NeutralType.TEXT}

        with engine.connect() as conn:
            for col_schema in columns:
                sa_col = col_map.get(col_schema.name.lower())
                if sa_col is None:
                    continue
                neutral, _ = TypeMapper.to_neutral(
                    col_schema.native_type,
                    self.dialect_name,
                    col_schema.length,
                    col_schema.precision,
                    col_schema.scale,
                )
                null_count = conn.execute(
                    select(func.count()).select_from(table).where(sa_col.is_(None))
                ).scalar_one()
                agg: dict[str, Any] = {
                    "null_count": int(null_count),
                    "neutral_type": neutral.value,
                }

                if neutral in numeric_types:
                    row = conn.execute(
                        select(
                            func.sum(sa_col),
                            func.min(sa_col),
                            func.max(sa_col),
                        ).select_from(table)
                    ).one()
                    agg["sum"] = float(row[0]) if row[0] is not None else None
                    agg["min"] = float(row[1]) if row[1] is not None else None
                    agg["max"] = float(row[2]) if row[2] is not None else None
                elif neutral in text_types:
                    # Order-independent hash over non-null stripped values
                    vals = conn.execute(
                        select(sa_col).select_from(table).where(sa_col.is_not(None))
                    ).scalars().all()
                    normalized = sorted(str(v).rstrip() for v in vals)
                    h = hashlib.sha256()
                    for item in normalized:
                        h.update(item.encode("utf-8", errors="replace"))
                        h.update(b"\x00")
                    agg["text_hash"] = h.hexdigest()

                results[col_schema.name.lower()] = agg

        return results
