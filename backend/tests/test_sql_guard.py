"""Tests for the secure Text-to-SQL layers: static guard, read-only executor and evaluation reference SQL."""
from __future__ import annotations

import pytest

from app.db import readonly_engine
from app.sqlguard.executor import QueryExecutionError, execute_sql
from app.sqlguard.guard import GuardError, validate_sql

SAFE_SQL = [
    "SELECT COUNT(*) AS n FROM orders",
    "SELECT region, COUNT(DISTINCT order_id) AS orders FROM orders GROUP BY region ORDER BY orders DESC",
    """WITH monthly AS (
         SELECT date_trunc('month', o.order_date) AS month, SUM(oi.line_total) AS revenue
         FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
         WHERE o.status = 'completed' GROUP BY 1)
       SELECT month, revenue FROM monthly ORDER BY month DESC LIMIT 3""",
    """SELECT p.category, SUM(oi.line_total) AS gross,
              SUM(oi.line_total) FILTER (WHERE o.device = 'mobile') AS mobile_gross
       FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
       JOIN products p ON p.product_id = oi.product_id
       WHERE o.status = 'completed' AND o.order_date >= '2026-06-01' AND o.order_date < '2026-07-01'
       GROUP BY 1 ORDER BY 2 DESC""",
    """SELECT EXTRACT(MONTH FROM order_date) AS m, TO_CHAR(order_date, 'YYYY-MM') AS ym,
              COUNT(*) FILTER (WHERE status = 'completed') AS c FROM orders GROUP BY 1, 2 ORDER BY 1""",
    "SELECT ROUND(SUM(line_total) / NULLIF(COUNT(DISTINCT order_id), 0), 2) AS aov FROM order_items oi JOIN orders o USING (order_id)",
    "SELECT ROUND(100.0 * SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) / COUNT(*), 2) AS cancel_rate FROM orders",
]

BAD_SQL = [
    "DROP TABLE orders",
    "DELETE FROM orders WHERE order_id = 1",
    "UPDATE orders SET status = 'completed'",
    "INSERT INTO customers (customer_id) VALUES (1)",
    "TRUNCATE TABLE website_events",
    "SELECT * FROM orders",
    "SELECT o.* FROM orders o",
    "SELECT email FROM customers",
    "SELECT full_name, customer_id FROM customers",
    "SELECT * FROM pg_catalog.pg_tables",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM customers; DROP TABLE orders",
    "SELECT 1; DELETE FROM refunds",
    "WITH x AS (DELETE FROM orders RETURNING order_id) SELECT order_id FROM x",
    "SELECT pg_sleep(10)",
    "SELECT (SELECT pg_read_file('/etc/passwd'))",
    "SELECT 1 FROM orders FOR UPDATE",
    "SELECT order_id INTO temp t FROM orders",
    "SELECT bogus FROM orders",
    "SELECT o.bogus FROM orders o",
    "SELECT COUNT(*) FROM orders WHERE order_date > now()",
    "SELECT * FROM orders o JOIN order_items oi ON oi.order_id = o.order_id",
    "SELECT order_id FROM orders; -- comment",
    "SELECT version()",
    "SELECT current_user, session_user",
    "UPDATE orders SET total_amount = 0 WHERE 1=1 --",
    # Whole-row references: a table alias used as a value expands to the entire row in
    # PostgreSQL, including the non-allowlisted PII columns (full_name, email).
    "SELECT c AS c FROM customers AS c",
    "SELECT c FROM customers AS c",
    "SELECT (c).full_name FROM customers AS c",
    "SELECT (c).email FROM customers AS c",
]


@pytest.mark.parametrize("sql", SAFE_SQL)
def test_guard_accepts_safe_selects(sql: str) -> None:
    g = validate_sql(sql)
    assert g.normalized_sql
    assert "orders" in g.tables


@pytest.mark.parametrize("sql", BAD_SQL)
def test_guard_rejects_unsafe_or_disallowed_sql(sql: str) -> None:
    with pytest.raises(GuardError):
        validate_sql(sql)


def test_guard_error_carries_a_code() -> None:
    with pytest.raises(GuardError) as ei:
        validate_sql("DELETE FROM refunds")
    assert ei.value.code
    assert ei.value.message


def test_guard_blocks_cte_wrapped_writes() -> None:
    with pytest.raises(GuardError):
        validate_sql("WITH d AS (UPDATE orders SET status = 'x' RETURNING order_id) SELECT * FROM d")


def test_guard_rejects_whole_row_references_with_a_dedicated_code() -> None:
    """`SELECT c AS c FROM customers c` returns the whole row (incl. full_name/email) in PostgreSQL."""
    for sql in (
        "SELECT c AS c FROM customers AS c",
        "SELECT c FROM customers AS c",
        "SELECT (c).full_name FROM customers AS c",
    ):
        with pytest.raises(GuardError) as ei:
            validate_sql(sql)
        assert ei.value.code == "whole_row_not_allowed", (sql, ei.value.code)


def test_execute_safe_query_and_row_types() -> None:
    res = execute_sql(
        "SELECT COUNT(*) AS orders, COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled FROM orders"
    )
    assert res.columns == ["orders", "cancelled"]
    assert res.row_count == 1
    assert isinstance(res.rows[0]["orders"], int) and res.rows[0]["orders"] > 1000
    assert 0 < res.rows[0]["cancelled"] < res.rows[0]["orders"]
    assert res.truncated is False
    assert res.duration_ms >= 0
    assert res.guard["tables"] == ["orders"]


def test_execute_applies_row_limit_and_marks_truncation() -> None:
    res = execute_sql("SELECT order_id, order_date FROM orders ORDER BY order_id", max_rows=5)
    assert res.row_count == 5
    assert len(res.rows) == 5
    assert res.truncated is True
    assert res.guard["limit"] == 5


def test_execute_rejects_dangerous_sql_before_touching_the_database() -> None:
    with pytest.raises(GuardError):
        execute_sql("DELETE FROM refunds")


def test_execute_timeout_is_reported() -> None:
    with pytest.raises(QueryExecutionError) as ei:
        execute_sql(
            "SELECT COUNT(*) FROM website_events a CROSS JOIN website_events b",
            timeout_ms=120,
        )
    assert ei.value.code == "timeout"
    assert "timeout" in str(ei.value).lower()


def test_readonly_role_cannot_write_even_without_the_guard() -> None:
    """Defence in depth: the DB role itself is read-only."""
    import psycopg

    from app.config import settings

    dsn = settings.readonly_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("DELETE FROM refunds WHERE false")
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("UPDATE orders SET status = 'completed' WHERE false")
        # The role is allowed to run the guarded query and read historical order data.
        with readonly_engine.connect() as c:
            assert c.exec_driver_sql("SELECT COUNT(*) FROM refunds").scalar_one() > 0


def test_readonly_role_cannot_read_pii_whole_rows_or_copilot_runs() -> None:
    """The database itself — not only the AST guard — keeps PII and run history out of reach.

    * `customers` is granted column by column; full_name and email are never granted, so both
      the columns and whole-row reads (`SELECT c FROM customers c`) fail with
      InsufficientPrivilege even when the guard is bypassed.
    * No table-level SELECT and no default privileges: `copilot_runs` (question history) is not
      readable by the role.
    """
    import psycopg

    from app.config import settings

    dsn = settings.readonly_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn, autocommit=True) as conn:
        for sql in (
            "SELECT full_name FROM customers LIMIT 1",
            "SELECT email FROM customers LIMIT 1",
            "SELECT c AS c FROM customers AS c LIMIT 1",
            "SELECT (c).full_name FROM customers AS c LIMIT 1",
            "SELECT COUNT(*) FROM copilot_runs",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql)
        # Allowlisted customer columns and the plain warehouse tables remain readable.
        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(DISTINCT region) FROM customers").fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] > 0
        assert conn.execute(
            "SELECT has_column_privilege('nexus_readonly', 'customers', 'full_name', 'SELECT')"
        ).fetchone()[0] is False
        assert conn.execute(
            "SELECT has_column_privilege('nexus_readonly', 'customers', 'email', 'SELECT')"
        ).fetchone()[0] is False
        assert conn.execute(
            "SELECT has_table_privilege('nexus_readonly', 'copilot_runs', 'SELECT')"
        ).fetchone()[0] is False
