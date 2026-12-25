"""Guarded execution of agent SQL against the read-only PostgreSQL connection."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as dtime
from decimal import Decimal
from typing import Any

import psycopg
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app.db import readonly_engine
from app.sqlguard.guard import GuardError, GuardResult, validate_sql


class QueryExecutionError(RuntimeError):
    """Raised when a guarded query fails (timeout, SQL error, read-only violation)."""

    def __init__(self, message: str, code: str = "execution_error"):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: float
    guard: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dtime):
        return value.isoformat()
    return value


def execute_sql(
    sql: str,
    *,
    max_rows: int | None = None,
    timeout_ms: int | None = None,
    sql_id: str | None = None,
) -> QueryResult:
    """Validate ``sql`` with the static guard, then run it in a read-only transaction."""
    row_limit = int(max_rows or settings.sql_max_rows)
    timeout = int(timeout_ms or settings.sql_statement_timeout_ms)

    try:
        guard: GuardResult = validate_sql(sql, max_rows=row_limit)
    except GuardError:
        raise

    t0 = time.perf_counter()
    try:
        with readonly_engine.connect() as conn:
            trans = conn.begin()
            try:
                # Defence in depth: even if the role had write privileges, the transaction is read-only.
                conn.exec_driver_sql(f"SET LOCAL statement_timeout = {timeout}")
                conn.exec_driver_sql("SET LOCAL default_transaction_read_only = on")
                result = conn.exec_driver_sql(guard.guarded_sql)
                columns = [str(c) for c in result.keys()]
                raw_rows = result.fetchall()
            finally:
                trans.rollback()
    except DBAPIError as exc:
        orig = getattr(exc, "orig", exc)
        text_msg = str(orig).strip().splitlines()[0] if str(orig).strip() else type(orig).__name__
        if isinstance(orig, psycopg.errors.QueryCanceled) or "statement timeout" in text_msg.lower():
            raise QueryExecutionError(
                f"Query exceeded the {timeout} ms statement timeout.", code="timeout"
            ) from exc
        if isinstance(orig, psycopg.errors.ReadOnlySqlTransaction) or "read-only" in text_msg.lower():
            raise QueryExecutionError("Write statements are not allowed (read-only transaction).", code="read_only") from exc
        raise QueryExecutionError(f"Database error: {text_msg[:400]}", code="db_error") from exc
    except QueryExecutionError:
        raise
    except Exception as exc:  # driver / connection problems
        raise QueryExecutionError(f"Query execution failed: {type(exc).__name__}: {str(exc)[:200]}", code="execution_error") from exc

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    truncated = len(raw_rows) > row_limit
    rows: list[dict[str, Any]] = []
    for raw in raw_rows[:row_limit]:
        rows.append({col: _jsonable(val) for col, val in zip(columns, raw)})
    return QueryResult(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
        duration_ms=duration_ms,
        guard={
            "tables": guard.tables,
            "columns": guard.columns,
            "functions": guard.functions,
            "limit": row_limit,
            "timeout_ms": timeout,
        },
    )
