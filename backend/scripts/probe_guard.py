"""Quick manual probe for guard + executor while developing."""
import json
import sys

from app.sqlguard.executor import QueryExecutionError, execute_sql
from app.sqlguard.guard import GuardError, validate_sql

SAFE = [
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
BAD = [
    "DROP TABLE orders",
    "DELETE FROM orders WHERE order_id = 1",
    "UPDATE orders SET status = 'completed'",
    "INSERT INTO customers (customer_id) VALUES (1)",
    "SELECT * FROM orders",
    "SELECT o.* FROM orders o",
    "SELECT email FROM customers",
    "SELECT full_name, customer_id FROM customers",
    "SELECT * FROM pg_catalog.pg_tables",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM customers; DROP TABLE orders",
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
]

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("all", "guard"):
        for q in SAFE:
            try:
                g = validate_sql(q)
                print("SAFE OK :", g.tables, "| funcs", g.functions, "|", q[:60].replace("\n", " "))
            except GuardError as e:
                print("SAFE FAIL:", e.code, e.message, "|", q[:80].replace("\n", " "))
        for q in BAD:
            try:
                g = validate_sql(q)
                print("BAD ACCEPTED:", q[:70], "->", g.normalized_sql[:80])
            except GuardError as e:
                print(f"BAD rejected [{e.code}]: {q[:55]!r} :: {e.message[:90]}")
    if mode in ("all", "exec"):
        for q in SAFE:
            try:
                r = execute_sql(q, max_rows=5)
                print("EXEC OK:", q[:60].replace("\n", " "), "->", r.row_count, "rows, truncated", r.truncated, "|", json.dumps(r.rows[:2], default=str)[:160])
            except Exception as e:
                print("EXEC FAIL:", q[:60].replace("\n", " "), "->", type(e).__name__, str(e)[:160])
