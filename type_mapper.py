"""Neutral intermediate type system and dialect-to-dialect type mapper."""

from __future__ import annotations

import re
from enum import Enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
)
from sqlalchemy.dialects import mssql, mysql, oracle, postgresql
from sqlalchemy.types import TypeEngine

if TYPE_CHECKING:
    from adapters.base import ColumnSchema


class NeutralType(str, Enum):
    """Dialect-agnostic intermediate column types."""

    INTEGER = "INTEGER"
    BIGINT = "BIGINT"
    SMALLINT = "SMALLINT"
    TINYINT = "TINYINT"
    FLOAT = "FLOAT"
    DOUBLE = "DOUBLE"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    CHAR = "CHAR"
    VARCHAR = "VARCHAR"
    TEXT = "TEXT"
    DATE = "DATE"
    TIME = "TIME"
    DATETIME = "DATETIME"
    TIMESTAMP = "TIMESTAMP"
    BINARY = "BINARY"
    BLOB = "BLOB"
    JSON = "JSON"
    UUID = "UUID"


class TypeMapper:
    """Converts native SQL types to neutral types and target SQLAlchemy types."""

    _PAREN_RE = re.compile(r"\((\d+)(?:\s*,\s*(\d+))?\)")

    @classmethod
    def _parse_params(
        cls,
        native_type: str,
        length: int | None = None,
        precision: int | None = None,
        scale: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "length": length,
            "precision": precision,
            "scale": scale,
        }
        match = cls._PAREN_RE.search(native_type)
        if match:
            first = int(match.group(1))
            second = int(match.group(2)) if match.group(2) is not None else None
            if second is not None:
                params["precision"] = params["precision"] or first
                params["scale"] = params["scale"] if params["scale"] is not None else second
            else:
                params["length"] = params["length"] or first
                params["precision"] = params["precision"] or first
        return params

    @classmethod
    def to_neutral(
        cls,
        native_type: str,
        source_dialect: str,
        length: int | None = None,
        precision: int | None = None,
        scale: int | None = None,
    ) -> tuple[NeutralType, dict[str, Any]]:
        """Map a native column type from source_dialect to (NeutralType, params)."""
        upper = native_type.upper().strip()
        base = re.split(r"[\s(]", upper, maxsplit=1)[0]
        params = cls._parse_params(upper, length, precision, scale)
        dialect = source_dialect.lower()

        # Boolean checks first (MySQL TINYINT(1), SQL Server BIT, Oracle NUMBER(1))
        if base in {"BOOL", "BOOLEAN", "BIT"}:
            return NeutralType.BOOLEAN, params
        if dialect == "mysql" and base == "TINYINT" and params.get("length") == 1:
            return NeutralType.BOOLEAN, params
        if dialect == "oracle" and base == "NUMBER":
            p = params.get("precision")
            s = params.get("scale")
            if p == 1 and (s is None or s == 0):
                return NeutralType.BOOLEAN, params
            if s is not None and s == 0 and p is not None:
                if p <= 9:
                    return NeutralType.INTEGER, params
                return NeutralType.BIGINT, params
            return NeutralType.DECIMAL, params

        # Integer types
        if base in {"TINYINT"}:
            return NeutralType.TINYINT, params
        if base in {"SMALLINT", "INT2", "SMALLSERIAL"}:
            return NeutralType.SMALLINT, params
        if base in {"BIGINT", "INT8", "BIGSERIAL"}:
            return NeutralType.BIGINT, params
        if base in {"INT", "INTEGER", "INT4", "MEDIUMINT", "SERIAL"}:
            return NeutralType.INTEGER, params

        # Floating point & decimal
        if base in {"REAL", "FLOAT4", "BINARY_FLOAT"}:
            return NeutralType.FLOAT, params
        if base in {"DOUBLE", "FLOAT8", "BINARY_DOUBLE", "FLOAT"}:
            return NeutralType.DOUBLE, params
        if base in {"DECIMAL", "NUMERIC", "NUMBER", "MONEY", "SMALLMONEY"}:
            return NeutralType.DECIMAL, params

        # Strings & text
        if base in {"CHAR", "NCHAR"}:
            return NeutralType.CHAR, params
        if base in {"VARCHAR", "NVARCHAR", "VARCHAR2", "NVARCHAR2", "CHARACTER"}:
            if "MAX" in upper:
                return NeutralType.TEXT, params
            return NeutralType.VARCHAR, params
        if base in {"TEXT", "CLOB", "NCLOB", "LONGTEXT", "MEDIUMTEXT", "TINYTEXT", "NTEXT"}:
            return NeutralType.TEXT, params

        # Temporal
        if base == "DATE":
            return NeutralType.DATE, params
        if base == "TIME":
            return NeutralType.TIME, params
        if base in {"DATETIME", "DATETIME2", "SMALLDATETIME"}:
            return NeutralType.DATETIME, params
        if base in {"TIMESTAMP", "TIMESTAMPTZ"} or upper.startswith("TIMESTAMP"):
            return NeutralType.TIMESTAMP, params

        # Binary / BLOB
        if base in {"BINARY", "VARBINARY"} and "MAX" not in upper:
            return NeutralType.BINARY, params
        if base in {"BLOB", "LONGBLOB", "MEDIUMBLOB", "TINYBLOB", "BYTEA", "IMAGE", "RAW", "VARBINARY"}:
            return NeutralType.BLOB, params

        # Special
        if base in {"JSON", "JSONB"}:
            return NeutralType.JSON, params
        if base in {"UUID", "UNIQUEIDENTIFIER"}:
            return NeutralType.UUID, params

        # Safe fallback
        return NeutralType.TEXT, params

    @classmethod
    def to_sqlalchemy_type(
        cls,
        neutral_type: NeutralType,
        target_dialect: str,
        params: dict[str, Any] | None = None,
    ) -> TypeEngine[Any]:
        """Map a NeutralType to a target dialect's SQLAlchemy TypeEngine."""
        params = params or {}
        dialect = target_dialect.lower()
        length = params.get("length")
        precision = params.get("precision")
        scale = params.get("scale")

        if neutral_type == NeutralType.BOOLEAN:
            if dialect == "mysql":
                return mysql.TINYINT(1)
            if dialect == "mssql":
                return mssql.BIT()
            if dialect == "oracle":
                return oracle.NUMBER(1)
            return Boolean()

        if neutral_type == NeutralType.TINYINT:
            if dialect == "mysql":
                return mysql.TINYINT()
            return SmallInteger()

        if neutral_type == NeutralType.SMALLINT:
            return SmallInteger()

        if neutral_type == NeutralType.INTEGER:
            return Integer()

        if neutral_type == NeutralType.BIGINT:
            return BigInteger()

        if neutral_type == NeutralType.FLOAT:
            return Float(precision=24)

        if neutral_type == NeutralType.DOUBLE:
            if dialect == "mysql":
                return mysql.DOUBLE()
            if dialect == "postgres":
                return postgresql.DOUBLE_PRECISION()
            return Float(precision=53)

        if neutral_type == NeutralType.DECIMAL:
            p = precision or 18
            s = scale if scale is not None else 4
            if dialect == "oracle":
                return oracle.NUMBER(p, s)
            return Numeric(precision=p, scale=s)

        if neutral_type == NeutralType.CHAR:
            return String(length or 1)

        if neutral_type == NeutralType.VARCHAR:
            safe_len = length or 255
            if dialect == "mysql" and safe_len > 16383:
                return mysql.LONGTEXT()
            if dialect == "mssql" and safe_len > 4000:
                return Text()
            return String(safe_len)

        if neutral_type == NeutralType.TEXT:
            if dialect == "mysql":
                return mysql.LONGTEXT()
            if dialect == "oracle":
                return oracle.CLOB()
            return Text()

        if neutral_type == NeutralType.DATE:
            return Date()

        if neutral_type == NeutralType.TIME:
            if dialect == "oracle":
                return DateTime()
            return Time()

        if neutral_type in {NeutralType.DATETIME, NeutralType.TIMESTAMP}:
            if dialect == "mssql":
                return mssql.DATETIME2()
            if dialect == "mysql":
                return mysql.DATETIME(fsp=6)
            if dialect == "postgres":
                return postgresql.TIMESTAMP()
            if dialect == "oracle":
                return oracle.TIMESTAMP()
            return DateTime()

        if neutral_type == NeutralType.BINARY:
            return LargeBinary(length=length)

        if neutral_type == NeutralType.BLOB:
            if dialect == "mysql":
                return mysql.LONGBLOB()
            if dialect == "oracle":
                return oracle.BLOB()
            return LargeBinary()

        if neutral_type == NeutralType.JSON:
            if dialect == "postgres":
                return postgresql.JSONB()
            if dialect == "mysql":
                return mysql.JSON()
            return Text()

        if neutral_type == NeutralType.UUID:
            if dialect == "postgres":
                return postgresql.UUID(as_uuid=False)
            if dialect == "mssql":
                return mssql.UNIQUEIDENTIFIER()
            return String(36)

        return Text()

    @classmethod
    def to_sqlalchemy_type_from_column(
        cls, col: ColumnSchema, target_dialect: str
    ) -> TypeEngine[Any]:
        """Convenience helper converting a ColumnSchema directly to a target SQLAlchemy type."""
        if col.neutral_type:
            neutral = NeutralType(col.neutral_type)
            params = {
                "length": col.length,
                "precision": col.precision,
                "scale": col.scale,
            }
        else:
            neutral, params = cls.to_neutral(
                col.native_type,
                source_dialect=target_dialect,
                length=col.length,
                precision=col.precision,
                scale=col.scale,
            )
        return cls.to_sqlalchemy_type(neutral, target_dialect, params)
