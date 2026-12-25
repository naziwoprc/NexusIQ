"""Deterministic investigation checks (read-only SQL executed through the guard).

Each check compares the current period with the previous period (or inspects the
current period) for one analytical dimension. The Investigator agent decides which
checks to run based on the question focus; every statement is traced and guarded.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.agents.offline_sql import _lit
from app.agents.timeparse import Period, same_period_last_year


@dataclass(frozen=True)
class CheckDef:
    id: str
    title: str
    purpose: str


CHECK_DEFS: dict[str, CheckDef] = {
    "headline": CheckDef("headline", "Revenue bridge: current vs previous period", "Size the change in revenue, refunds, profit, orders, AOV"),
    "headline_yoy": CheckDef("headline_yoy", "Year-over-year context", "Check whether the change is seasonal"),
    "monthly_trend": CheckDef("monthly_trend", "Revenue by month (trailing 12 months)", "Put the current period in context of the yearly trend"),
    "category": CheckDef("category", "Net revenue by category: current vs previous", "Find which categories drove the change"),
    "products": CheckDef("products", "Net revenue by product: current vs previous", "Find products behind the category move"),
    "region": CheckDef("region", "Net revenue by region: current vs previous", "Check whether the change is regional"),
    "segment": CheckDef("segment", "Net revenue by customer segment: current vs previous", "Check whether the change is segment-specific"),
    "conversion_by_device": CheckDef("conversion_by_device", "Traffic funnel by device: current vs previous", "Separate traffic, conversion and checkout-completion effects"),
    "cancellations": CheckDef("cancellations", "Cancellation rate: laptop vs non-laptop orders", "Measure the change in cancellations"),
    "cancel_reasons": CheckDef("cancel_reasons", "Cancellation reasons in current period", "Explain why orders were cancelled"),
    "refunds_by_category": CheckDef("refunds_by_category", "Approved refunds by category: current vs previous", "Measure the refund increase by category"),
    "refund_top_products": CheckDef("refund_top_products", "Top refunded products in current period", "Identify the products behind the refund increase"),
    "refund_reasons": CheckDef("refund_reasons", "Refund reasons in current period", "Explain why customers refunded"),
    "refund_top_reasons": CheckDef("refund_top_reasons", "Refund reasons for the top refunded product", "Pinpoint the reason for the top refunded product"),
    "payment_failures": CheckDef("payment_failures", "Payment failure rate by device and channel", "Test for a checkout/payment failure"),
    "payment_failure_reasons": CheckDef("payment_failure_reasons", "Failed payment reasons in current period", "Identify the failing payment path"),
    "tickets": CheckDef("tickets", "Support tickets by category: current vs previous", "Corroborate customer pain with support demand"),
}

FOCUS_CHECKS: dict[str, list[str]] = {
    "revenue_drop": ["headline", "headline_yoy", "monthly_trend", "category", "products", "region", "segment",
                     "conversion_by_device", "cancellations", "cancel_reasons",
                     "refunds_by_category", "refund_top_products", "refund_reasons", "refund_top_reasons",
                     "payment_failures", "payment_failure_reasons", "tickets"],
    "profit": ["headline", "headline_yoy", "monthly_trend", "category", "products", "region", "segment",
               "conversion_by_device", "cancellations", "cancel_reasons",
               "refunds_by_category", "refund_top_products", "refund_reasons", "refund_top_reasons",
               "payment_failures", "payment_failure_reasons", "tickets"],
    "category": ["headline", "headline_yoy", "monthly_trend", "category", "products", "conversion_by_device",
                 "cancellations", "cancel_reasons", "refunds_by_category", "refund_top_products", "refund_reasons"],
    "funnel": ["headline", "monthly_trend", "category", "conversion_by_device", "payment_failures", "payment_failure_reasons",
               "cancellations", "cancel_reasons", "refunds_by_category", "refund_top_products"],
    "conversion": ["headline", "monthly_trend", "conversion_by_device", "category", "cancellations", "cancel_reasons",
                   "refunds_by_category", "refund_top_products", "payment_failures", "payment_failure_reasons", "tickets"],
    "refunds": ["headline", "monthly_trend", "refunds_by_category", "refund_top_products", "refund_reasons", "refund_top_reasons",
                "category"],
    "product_refunds": ["headline", "monthly_trend", "refund_top_products", "refund_top_reasons", "refund_reasons",
                        "refunds_by_category"],
    "cancellations": ["headline", "monthly_trend", "cancellations", "cancel_reasons", "category", "conversion_by_device",
                      "payment_failures", "payment_failure_reasons"],
    "traffic": ["headline", "monthly_trend", "conversion_by_device", "payment_failures", "cancellations"],
    "general": ["headline", "headline_yoy", "monthly_trend", "category", "products", "region", "segment",
                "conversion_by_device", "cancellations", "cancel_reasons",
                "refunds_by_category", "refund_top_products", "refund_reasons", "refund_top_reasons",
                "payment_failures", "payment_failure_reasons", "tickets"],
}


def _periods(cur: Period, prev: Period) -> str:
    return (
        "WITH periods(period, s, e) AS ("
        f"SELECT 'current', DATE '{cur.start.isoformat()}', DATE '{cur.end_excl.isoformat()}' "
        "UNION ALL "
        f"SELECT 'previous', DATE '{prev.start.isoformat()}', DATE '{prev.end_excl.isoformat()}'"
        ")"
    )


def build_check_sql(check_id: str, cur: Period, prev: Period, *, top_product: str | None = None, yoy_period: Period | None = None) -> str:
    """Return the guarded SQL for a check id."""
    # ------------------------------------------------------------------ headline
    if check_id in {"headline", "headline_yoy"}:
        p = yoy_period if check_id == "headline_yoy" and yoy_period is not None else prev
        return (
            _periods(cur, p) + """,
gross AS (
  SELECT pe.period,
         COALESCE(SUM(oi.line_total), 0) AS gross_revenue,
         COALESCE(SUM(oi.quantity * oi.unit_cost), 0) AS cogs,
         COUNT(DISTINCT o.order_id) AS completed_orders,
         COUNT(DISTINCT o.customer_id) AS active_customers
  FROM periods pe
  LEFT JOIN orders o ON o.status = 'completed' AND o.order_date >= pe.s AND o.order_date < pe.e
  LEFT JOIN order_items oi ON oi.order_id = o.order_id
  GROUP BY pe.period
),
ref AS (
  SELECT pe.period, COALESCE(SUM(r.amount), 0) AS refunds
  FROM periods pe
  LEFT JOIN refunds r ON r.status = 'approved' AND r.refunded_at >= pe.s AND r.refunded_at < pe.e
  GROUP BY pe.period
)
SELECT g.period,
       ROUND(g.gross_revenue, 2) AS gross_revenue,
       ROUND(g.cogs, 2) AS cogs,
       ROUND(f.refunds, 2) AS refunds,
       ROUND(g.gross_revenue - f.refunds, 2) AS net_revenue,
       ROUND(g.gross_revenue - g.cogs - f.refunds, 2) AS gross_profit,
       g.completed_orders,
       g.active_customers,
       ROUND(g.gross_revenue / NULLIF(g.completed_orders, 0), 2) AS aov
FROM gross g JOIN ref f ON f.period = g.period
ORDER BY CASE g.period WHEN 'previous' THEN 0 ELSE 1 END"""
        )

    # ------------------------------------------------------------------ category / region / segment / products
    if check_id in {"category", "products", "region", "segment"}:
        if check_id == "category":
            dim = "p.category"
            label = "category"
        elif check_id == "products":
            dim = "p.name"
            label = "product"
        elif check_id == "region":
            dim = "o.region"
            label = "region"
        else:
            dim = "o.segment"
            label = "segment"
        extra_g = ", p.category" if check_id == "products" else ""
        extra_r = ", p.category" if check_id == "products" else ""
        extra_sel = ", COALESCE(g.category, r.category) AS category" if check_id == "products" else ""
        extra_join = " AND r.category = g.category" if check_id == "products" else ""
        group_extra_g = ", p.category" if check_id == "products" else ""
        group_extra_r = ", p.category" if check_id == "products" else ""
        order_extra = ", category" if check_id == "products" else ""
        return (
            _periods(cur, prev) + f""",
g AS (
  SELECT pe.period, {dim} AS label{extra_g},
         SUM(oi.line_total) AS gross_revenue,
         SUM(oi.quantity * oi.unit_cost) AS cogs,
         SUM(oi.quantity) AS units,
         COUNT(DISTINCT o.order_id) AS line_orders
  FROM periods pe
  JOIN orders o ON o.status = 'completed' AND o.order_date >= pe.s AND o.order_date < pe.e
  JOIN order_items oi ON oi.order_id = o.order_id
  JOIN products p ON p.product_id = oi.product_id
  GROUP BY pe.period, {dim}{group_extra_g}
),
r AS (
  SELECT pe.period, {dim} AS label{extra_r},
         SUM(rf.amount) AS refunds
  FROM periods pe
  JOIN refunds rf ON rf.status = 'approved' AND rf.refunded_at >= pe.s AND rf.refunded_at < pe.e
  JOIN order_items oi ON oi.order_item_id = rf.order_item_id
  JOIN products p ON p.product_id = oi.product_id
  JOIN orders o ON o.order_id = rf.order_id
  GROUP BY pe.period, {dim}{group_extra_r}
)
SELECT COALESCE(g.period, r.period) AS period,
       COALESCE(g.label, r.label) AS {label}{extra_sel},
       ROUND(COALESCE(g.gross_revenue, 0), 2) AS gross_revenue,
       ROUND(COALESCE(g.cogs, 0), 2) AS cogs,
       COALESCE(g.units, 0) AS units,
       COALESCE(g.line_orders, 0) AS line_orders,
       ROUND(COALESCE(r.refunds, 0), 2) AS refunds,
       ROUND(COALESCE(g.gross_revenue, 0) - COALESCE(r.refunds, 0), 2) AS net_revenue,
       ROUND(COALESCE(g.gross_revenue, 0) - COALESCE(g.cogs, 0) - COALESCE(r.refunds, 0), 2) AS gross_profit
FROM g FULL OUTER JOIN r ON r.period = g.period AND r.label = g.label{extra_join}
ORDER BY CASE COALESCE(g.period, r.period) WHEN 'previous' THEN 0 ELSE 1 END, net_revenue DESC{order_extra}"""
        )

    # ------------------------------------------------------------------ trailing 12 months
    if check_id == "monthly_trend":
        from datetime import date, timedelta

        start = date(cur.end_incl.year, cur.end_incl.month, 1)
        for _ in range(11):
            start = date(start.year - (1 if start.month == 1 else 0), 12 if start.month == 1 else start.month - 1, 1)
        end_excl = cur.end_excl
        return (
            "WITH months AS ("
            "SELECT DISTINCT date_trunc('month', o.order_date)::date AS m "
            "FROM orders o "
            f"WHERE o.order_date >= DATE '{start.isoformat()}' AND o.order_date < DATE '{end_excl.isoformat()}'"
            "), g AS ("
            "SELECT date_trunc('month', o.order_date)::date AS m, SUM(oi.line_total) AS gross, SUM(oi.quantity * oi.unit_cost) AS cogs, "
            "COUNT(DISTINCT o.order_id) AS orders "
            "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
            f"WHERE o.status = 'completed' AND o.order_date >= DATE '{start.isoformat()}' AND o.order_date < DATE '{end_excl.isoformat()}' "
            "GROUP BY 1"
            "), r AS ("
            "SELECT date_trunc('month', refunded_at)::date AS m, SUM(amount) AS refunds "
            "FROM refunds "
            f"WHERE status = 'approved' AND refunded_at >= DATE '{start.isoformat()}' AND refunded_at < DATE '{end_excl.isoformat()}' "
            "GROUP BY 1"
            ") "
            "SELECT months.m::text AS month, TO_CHAR(months.m, 'Mon YYYY') AS label, "
            "ROUND(COALESCE(g.gross, 0), 2) AS gross_revenue, ROUND(COALESCE(g.cogs, 0), 2) AS cogs, "
            "ROUND(COALESCE(r.refunds, 0), 2) AS refunds, "
            "ROUND(COALESCE(g.gross, 0) - COALESCE(r.refunds, 0), 2) AS net_revenue, "
            "ROUND(COALESCE(g.gross, 0) - COALESCE(g.cogs, 0) - COALESCE(r.refunds, 0), 2) AS gross_profit, "
            "COALESCE(g.orders, 0) AS completed_orders "
            "FROM months LEFT JOIN g ON g.m = months.m LEFT JOIN r ON r.m = months.m ORDER BY months.m"
        )

    # ------------------------------------------------------------------ funnel by device
    if check_id == "conversion_by_device":
        return (
            _periods(cur, prev) + """,
e AS (
  SELECT pe.period, w.device,
         COUNT(DISTINCT w.session_id) AS sessions,
         COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'product_view') AS product_view_sessions,
         COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'add_to_cart') AS add_to_cart_sessions,
         COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'checkout_start') AS checkout_sessions,
         COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'purchase') AS purchase_sessions
  FROM periods pe
  JOIN website_events w ON w.occurred_at >= pe.s AND w.occurred_at < pe.e
  GROUP BY pe.period, w.device
)
SELECT period, device, sessions, product_view_sessions, add_to_cart_sessions, checkout_sessions, purchase_sessions,
       ROUND(100.0 * purchase_sessions / NULLIF(sessions, 0), 2) AS conversion_rate,
       ROUND(100.0 * checkout_sessions / NULLIF(sessions, 0), 2) AS checkout_start_rate,
       ROUND(100.0 * purchase_sessions / NULLIF(checkout_sessions, 0), 2) AS checkout_completion_rate
FROM e
ORDER BY CASE period WHEN 'previous' THEN 0 ELSE 1 END, device"""
        )

    # ------------------------------------------------------------------ cancellations
    if check_id == "cancellations":
        return (
            _periods(cur, prev) + """,
o AS (
  SELECT pe.period, ord.order_id,
         (ord.status = 'cancelled') AS is_cancelled,
         EXISTS (
           SELECT 1 FROM order_items oi JOIN products p ON p.product_id = oi.product_id
           WHERE oi.order_id = ord.order_id AND p.category = 'Laptops'
         ) AS has_laptop
  FROM periods pe
  JOIN orders ord ON ord.order_date >= pe.s AND ord.order_date < pe.e
)
SELECT period, has_laptop,
       COUNT(*) AS orders,
       COUNT(*) FILTER (WHERE is_cancelled) AS cancelled_orders,
       ROUND(100.0 * COUNT(*) FILTER (WHERE is_cancelled) / NULLIF(COUNT(*), 0), 2) AS cancellation_rate
FROM o
GROUP BY period, has_laptop
ORDER BY CASE period WHEN 'previous' THEN 0 ELSE 1 END, has_laptop"""
        )

    if check_id == "cancel_reasons":
        rc = f"ord.order_date >= DATE '{cur.start.isoformat()}' AND ord.order_date < DATE '{cur.end_excl.isoformat()}'"
        return (
            "SELECT ord.cancel_reason AS cancel_reason, "
            "COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM order_items oi JOIN products p ON p.product_id = oi.product_id "
            "WHERE oi.order_id = ord.order_id AND p.category = 'Laptops')) AS laptop_orders, "
            "COUNT(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM order_items oi JOIN products p ON p.product_id = oi.product_id "
            "WHERE oi.order_id = ord.order_id AND p.category = 'Laptops')) AS other_orders "
            f"FROM orders ord WHERE ord.status = 'cancelled' AND {rc} "
            "GROUP BY ord.cancel_reason ORDER BY COUNT(*) DESC"
        )

    # ------------------------------------------------------------------ refunds
    if check_id == "refunds_by_category":
        return (
            _periods(cur, prev) + """,
rf AS (
  SELECT pe.period, p.category, COUNT(*) AS refunds_count, SUM(r.amount) AS refund_amount
  FROM periods pe
  JOIN refunds r ON r.status = 'approved' AND r.refunded_at >= pe.s AND r.refunded_at < pe.e
  JOIN order_items oi ON oi.order_item_id = r.order_item_id
  JOIN products p ON p.product_id = oi.product_id
  GROUP BY pe.period, p.category
)
SELECT period, category, refunds_count, ROUND(refund_amount, 2) AS refund_amount
FROM rf
ORDER BY CASE period WHEN 'previous' THEN 0 ELSE 1 END, refund_amount DESC"""
        )

    if check_id == "refund_top_products":
        rc = f"r.refunded_at >= DATE '{cur.start.isoformat()}' AND r.refunded_at < DATE '{cur.end_excl.isoformat()}'"
        return (
            "SELECT p.name AS product, p.category AS category, COUNT(*) AS refunds_count, "
            "ROUND(SUM(r.amount), 2) AS refund_amount, ROUND(AVG(r.amount), 2) AS avg_refund "
            "FROM refunds r JOIN order_items oi ON oi.order_item_id = r.order_item_id "
            "JOIN products p ON p.product_id = oi.product_id "
            f"WHERE r.status = 'approved' AND {rc} "
            "GROUP BY p.name, p.category ORDER BY refund_amount DESC"
        )

    if check_id == "refund_reasons":
        rc = f"r.refunded_at >= DATE '{cur.start.isoformat()}' AND r.refunded_at < DATE '{cur.end_excl.isoformat()}'"
        return (
            "SELECT r.reason AS reason, "
            "COUNT(*) FILTER (WHERE p.category = 'Laptops') AS laptop_refunds, "
            "ROUND(COALESCE(SUM(r.amount) FILTER (WHERE p.category = 'Laptops'), 0), 2) AS laptop_amount, "
            "COUNT(*) FILTER (WHERE p.category <> 'Laptops') AS other_refunds, "
            "ROUND(COALESCE(SUM(r.amount) FILTER (WHERE p.category <> 'Laptops'), 0), 2) AS other_amount "
            "FROM refunds r JOIN order_items oi ON oi.order_item_id = r.order_item_id "
            "JOIN products p ON p.product_id = oi.product_id "
            f"WHERE r.status = 'approved' AND {rc} "
            "GROUP BY r.reason ORDER BY laptop_amount DESC, other_amount DESC"
        )

    if check_id == "refund_top_reasons":
        rc = f"r.refunded_at >= DATE '{cur.start.isoformat()}' AND r.refunded_at < DATE '{cur.end_excl.isoformat()}'"
        prod = _lit(top_product) if top_product else "''"
        return (
            "SELECT r.reason AS reason, COUNT(*) AS refunds_count, ROUND(SUM(r.amount), 2) AS refund_amount "
            "FROM refunds r JOIN order_items oi ON oi.order_item_id = r.order_item_id "
            "JOIN products p ON p.product_id = oi.product_id "
            f"WHERE r.status = 'approved' AND {rc} AND p.name = {prod} "
            "GROUP BY r.reason ORDER BY refund_amount DESC"
        )

    # ------------------------------------------------------------------ payments & tickets
    if check_id == "payment_failures":
        return (
            _periods(cur, prev) + """,
p AS (
  SELECT pe.period, o.device, o.channel,
         COUNT(*) AS payments,
         COUNT(*) FILTER (WHERE pay.status = 'failed') AS failed_payments
  FROM periods pe
  JOIN orders o ON o.order_date >= pe.s AND o.order_date < pe.e
  JOIN payments pay ON pay.order_id = o.order_id
  GROUP BY pe.period, o.device, o.channel
)
SELECT period, device, channel, payments, failed_payments,
       ROUND(100.0 * failed_payments / NULLIF(payments, 0), 2) AS failure_rate
FROM p
ORDER BY CASE period WHEN 'previous' THEN 0 ELSE 1 END, device, channel"""
        )

    if check_id == "payment_failure_reasons":
        rc = f"o.order_date >= DATE '{cur.start.isoformat()}' AND o.order_date < DATE '{cur.end_excl.isoformat()}'"
        return (
            "SELECT pay.failure_reason AS failure_reason, o.device AS device, COUNT(*) AS failed_payments "
            "FROM payments pay JOIN orders o ON o.order_id = pay.order_id "
            f"WHERE pay.status = 'failed' AND {rc} "
            "GROUP BY pay.failure_reason, o.device ORDER BY failed_payments DESC"
        )

    if check_id == "tickets":
        return (
            _periods(cur, prev) + """,
t AS (
  SELECT pe.period, st.category, COUNT(*) AS tickets,
         AVG(st.first_response_minutes) AS avg_first_response_minutes
  FROM periods pe
  JOIN support_tickets st ON st.created_at >= pe.s AND st.created_at < pe.e
  GROUP BY pe.period, st.category
)
SELECT period, category, tickets, ROUND(avg_first_response_minutes, 1) AS avg_first_response_minutes
FROM t
ORDER BY CASE period WHEN 'previous' THEN 0 ELSE 1 END, category"""
        )

    raise ValueError(f"Unknown check id: {check_id}")


def yoy_for(cur: Period) -> Period:
    return same_period_last_year(cur)
