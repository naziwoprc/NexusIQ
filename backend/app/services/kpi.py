"""Overview KPIs, trends, category mix and health signals (direct SQL on the owner connection)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.data.constants import DATA_END, DATA_START
from app.db import engine
from app.services.anomalies import get_anomalies_between
from app.services.formatting import format_money, format_number, format_percent, pct_change, round2, to_float

# ------------------------------------------------------------------ metric definitions
# Single source of truth for the metric formulas: the SQL prompt (app.agents.prompts)
# renders these directly, and the KPI calculations below implement them.
# gross_revenue   = SUM(order_items.line_total) for orders with status='completed' (by order_date)
# refunds         = SUM(refunds.amount) for status='approved' (by refunded_at)
# net_revenue     = gross_revenue - refunds
# cogs            = SUM(order_items.quantity * order_items.unit_cost) on completed orders
# gross_profit    = gross_revenue - cogs - refunds
# aov             = gross_revenue / completed orders
# conversion_rate = sessions with a 'purchase' event / all sessions (website_events)
# cancellation_rate = cancelled orders / all orders placed
# refund_rate     = approved refunds / gross_revenue
METRIC_DEFINITIONS: dict[str, str] = {
    "gross_revenue": "SUM(order_items.line_total) over orders with status='completed', attributed to the month of orders.order_date",
    "approved refunds": "SUM(refunds.amount) where refunds.status='approved', attributed to the month of refunds.refunded_at; join refunds.order_item_id -> order_items -> products for category/product",
    "net_revenue": "gross_revenue - approved refunds",
    "cogs": "SUM(order_items.quantity * order_items.unit_cost) on completed orders",
    "gross_profit": "gross_revenue - cogs - approved refunds",
    "completed orders": "COUNT(DISTINCT orders.order_id) with status='completed'",
    "active customers": "COUNT(DISTINCT orders.customer_id) over orders with status='completed' placed in the period (by orders.order_date)",
    "AOV": "gross_revenue / completed orders",
    "conversion_rate": "100 * sessions with a 'purchase' event / all sessions in website_events (COUNT DISTINCT session_id)",
    "checkout_start_rate": "sessions with 'checkout_start' / sessions",
    "checkout_completion_rate": "purchase sessions / checkout_start sessions",
    "cancellation_rate": "100 * orders with status='cancelled' / all placed orders in the period (by order_date)",
    "refund_rate": "100 * approved refunds / gross_revenue",
    "payment failure rate": "failed payments / all payments (payments joined to orders by order_id, orders in period)",
}


def parse_date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def resolve_period(start: str | date | None, end: str | date | None) -> tuple[date, date]:
    """Return an inclusive (start, end) period clamped to the dataset window."""
    e = parse_date(end) or DATA_END
    s = parse_date(start) or (e - timedelta(days=89))
    s = max(s, DATA_START)
    e = min(e, DATA_END)
    if s > e:
        raise ValueError("start must be on or before end (and inside the data window)")
    return s, e


def _shift_month(d: date, months: int) -> date:
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    return date(y, m, 1)


def _bucket_label(bucket: date, granularity: str) -> str:
    if granularity == "month":
        return bucket.strftime("%b %Y")
    if granularity == "week":
        return bucket.strftime("%b %d")
    return bucket.strftime("%b %d")


def _build_buckets(start: date, end_incl: date, granularity: str) -> list[date]:
    if granularity == "month":
        out, cur = [], start.replace(day=1)
        while cur <= end_incl:
            out.append(cur)
            cur = _shift_month(cur, 1)
        return out
    if granularity == "week":
        cur = start - timedelta(days=start.weekday())
        out = []
        while cur <= end_incl:
            out.append(cur)
            cur += timedelta(days=7)
        return out
    out, cur = [], start
    while cur <= end_incl:
        out.append(cur)
        cur += timedelta(days=1)
    return out


def _bucket_of(day: date, granularity: str) -> date:
    if granularity == "month":
        return day.replace(day=1)
    if granularity == "week":
        return day - timedelta(days=day.weekday())
    return day


def _period_totals(conn: Connection, start: date, end_excl: date) -> dict[str, float]:
    params = {"start": start, "end": end_excl}
    row = conn.execute(
        text(
            """
            SELECT COALESCE(SUM(oi.line_total), 0) AS gross_revenue,
                   COALESCE(SUM(oi.quantity * oi.unit_cost), 0) AS cogs,
                   COUNT(DISTINCT o.order_id) AS completed_orders,
                   COUNT(DISTINCT o.customer_id) AS active_customers
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.order_id
            WHERE o.status = 'completed' AND o.order_date >= :start AND o.order_date < :end
            """
        ),
        params,
    ).mappings().one()
    refunds = conn.execute(
        text(
            """
            SELECT COALESCE(SUM(amount), 0)
            FROM refunds
            WHERE status = 'approved' AND refunded_at >= :start AND refunded_at < :end
            """
        ),
        params,
    ).scalar_one()
    gross = to_float(row["gross_revenue"])
    cogs = to_float(row["cogs"])
    refunds = to_float(refunds)
    orders = int(row["completed_orders"])
    customers = int(row["active_customers"])
    return {
        "gross_revenue": gross,
        "refunds": refunds,
        "net_revenue": gross - refunds,
        "cogs": cogs,
        "gross_profit": gross - cogs - refunds,
        "completed_orders": orders,
        "active_customers": customers,
        "aov": gross / orders if orders else 0.0,
    }


def _signals(conn: Connection, start: date, end_excl: date, totals: dict[str, float]) -> dict[str, float]:
    params = {"start": start, "end": end_excl}
    ev = conn.execute(
        text(
            """
            SELECT COUNT(DISTINCT session_id) AS sessions,
                   COUNT(DISTINCT session_id) FILTER (WHERE event_type = 'purchase') AS purchase_sessions
            FROM website_events
            WHERE occurred_at >= :start AND occurred_at < :end
            """
        ),
        params,
    ).mappings().one()
    sessions = int(ev["sessions"] or 0)
    purchases = int(ev["purchase_sessions"] or 0)
    cancel = conn.execute(
        text(
            """
            SELECT COUNT(*) AS total_orders,
                   COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled_orders
            FROM orders
            WHERE order_date >= :start AND order_date < :end
            """
        ),
        params,
    ).mappings().one()
    total_orders = int(cancel["total_orders"] or 0)
    cancelled = int(cancel["cancelled_orders"] or 0)
    gross = totals["gross_revenue"]
    return {
        "sessions": float(sessions),
        "conversion_rate": (purchases / sessions * 100.0) if sessions else 0.0,
        "cancellation_rate": (cancelled / total_orders * 100.0) if total_orders else 0.0,
        "refund_rate": (totals["refunds"] / gross * 100.0) if gross else 0.0,
    }


def get_overview(start: str | date | None = None, end: str | date | None = None) -> dict[str, Any]:
    start_d, end_d = resolve_period(start, end)
    end_excl = end_d + timedelta(days=1)
    n_days = (end_d - start_d).days + 1
    prev_end_d = start_d - timedelta(days=1)
    prev_start_d = prev_end_d - timedelta(days=n_days - 1)
    prev_end_excl = start_d

    granularity = "day" if n_days <= 45 else ("week" if n_days <= 180 else "month")

    with engine.connect() as conn:
        cur = _period_totals(conn, start_d, end_excl)
        prev = _period_totals(conn, prev_start_d, prev_end_excl)
        cur_sig = _signals(conn, start_d, end_excl, cur)
        prev_sig = _signals(conn, prev_start_d, prev_end_excl, prev)

        # daily series (gross / cogs / orders) and refunds
        gross_rows = conn.execute(
            text(
                """
                SELECT (o.order_date AT TIME ZONE 'UTC')::date AS day,
                       SUM(oi.line_total) AS gross,
                       SUM(oi.quantity * oi.unit_cost) AS cogs,
                       COUNT(DISTINCT o.order_id) AS orders
                FROM orders o
                JOIN order_items oi ON oi.order_id = o.order_id
                WHERE o.status = 'completed' AND o.order_date >= :start AND o.order_date < :end
                GROUP BY 1
                """
            ),
            {"start": start_d, "end": end_excl},
        ).mappings().all()
        refund_rows = conn.execute(
            text(
                """
                SELECT (refunded_at AT TIME ZONE 'UTC')::date AS day, SUM(amount) AS refunds
                FROM refunds
                WHERE status = 'approved' AND refunded_at >= :start AND refunded_at < :end
                GROUP BY 1
                """
            ),
            {"start": start_d, "end": end_excl},
        ).mappings().all()

        cat_cur = _category_breakdown(conn, start_d, end_excl)
        cat_prev = _category_breakdown(conn, prev_start_d, prev_end_excl)
        alerts, immature_weeks = get_anomalies_between(conn, start_d, end_d)

    # ------------------------------------------------------------- trend buckets
    buckets = _build_buckets(start_d, end_d, granularity)
    series: dict[date, dict[str, float]] = {
        b: {"gross_revenue": 0.0, "refunds": 0.0, "cogs": 0.0, "orders": 0} for b in buckets
    }
    for r in gross_rows:
        b = _bucket_of(r["day"], granularity)
        if b in series:
            series[b]["gross_revenue"] += to_float(r["gross"])
            series[b]["cogs"] += to_float(r["cogs"])
            series[b]["orders"] += int(r["orders"])
    for r in refund_rows:
        b = _bucket_of(r["day"], granularity)
        if b in series:
            series[b]["refunds"] += to_float(r["refunds"])

    trend = []
    for b in buckets:
        s = series[b]
        net = s["gross_revenue"] - s["refunds"]
        trend.append(
            {
                "bucket": b.isoformat(),
                "label": _bucket_label(b, granularity),
                "net_revenue": round2(net),
                "gross_revenue": round2(s["gross_revenue"]),
                "refunds": round2(s["refunds"]),
                "orders": int(s["orders"]),
            }
        )

    # ------------------------------------------------------------------ KPI cards
    def delta_pct(c: float, p: float) -> float | None:
        return pct_change(c, p)

    kpi_defs = [
        ("net_revenue", "Net revenue", cur["net_revenue"], prev["net_revenue"], "currency", True),
        ("gross_profit", "Gross profit", cur["gross_profit"], prev["gross_profit"], "currency", True),
        ("completed_orders", "Completed orders", cur["completed_orders"], prev["completed_orders"], "number", True),
        ("active_customers", "Active customers", cur["active_customers"], prev["active_customers"], "number", True),
        ("aov", "Avg. order value", cur["aov"], prev["aov"], "currency", True),
    ]
    kpis = []
    for key, label, cval, pval, fmt, higher_better in kpi_defs:
        if fmt == "currency":
            display = format_money(cval)
        else:
            display = format_number(cval)
        dp = delta_pct(cval, pval)
        direction = "flat" if dp is None or abs(dp) < 0.05 else ("up" if dp > 0 else "down")
        kpis.append(
            {
                "key": key,
                "label": label,
                "value": round2(cval),
                "previous": round2(pval),
                "display": display,
                "format": fmt,
                "delta_pct": dp,
                "direction": direction,
                "higher_is_better": higher_better,
                "good": None if dp is None else ((dp >= 0) == higher_better),
            }
        )

    # -------------------------------------------------------------- signals block
    signal_defs = [
        ("conversion_rate", "Conversion rate", "Share of sessions with a purchase event", "higher"),
        ("cancellation_rate", "Cancellation rate", "Cancelled orders / all orders placed", "lower"),
        ("refund_rate", "Refund rate", "Approved refunds / gross revenue", "lower"),
    ]
    signals = []
    for key, label, hint, better in signal_defs:
        cval, pval = cur_sig[key], prev_sig[key]
        diff = cval - pval
        signals.append(
            {
                "key": key,
                "label": label,
                "hint": hint,
                "value": round2(cval),
                "previous": round2(pval),
                "display": format_percent(cval),
                "previous_display": format_percent(pval),
                "delta_pp": round(diff, 2),
                "delta_pct": pct_change(cval, pval),
                "better": better,
                "worsened": (diff > 0) if better == "lower" else (diff < 0),
            }
        )

    # ---------------------------------------------------------- category breakdown
    categories = []
    total_net = sum(c["net_revenue"] for c in cat_cur) or 0.0
    prev_map = {c["category"]: c for c in cat_prev}
    for c in sorted(cat_cur, key=lambda x: x["net_revenue"], reverse=True):
        p = prev_map.get(c["category"], {})
        net = c["net_revenue"]
        prev_net = to_float(p.get("net_revenue", 0.0))
        categories.append(
            {
                "category": c["category"],
                "net_revenue": round2(net),
                "gross_revenue": round2(c["gross_revenue"]),
                "refunds": round2(c["refunds"]),
                "share_pct": round(net / total_net * 100.0, 1) if total_net else 0.0,
                "change_pct": pct_change(net, prev_net),
                "previous_net_revenue": round2(prev_net),
            }
        )

    return {
        "period": {"start": start_d.isoformat(), "end": end_d.isoformat(), "days": n_days, "granularity": granularity},
        "previous_period": {"start": prev_start_d.isoformat(), "end": prev_end_d.isoformat()},
        "kpis": kpis,
        "signals": signals,
        "alerts": alerts,
        "immature_weeks": immature_weeks,
        "trend": trend,
        "categories": categories,
        "data_window": {"start": DATA_START.isoformat(), "end": DATA_END.isoformat()},
        "totals": {
            "gross_revenue": round2(cur["gross_revenue"]),
            "refunds": round2(cur["refunds"]),
            "net_revenue": round2(cur["net_revenue"]),
            "gross_profit": round2(cur["gross_profit"]),
        },
    }


def _category_breakdown(conn: Connection, start: date, end_excl: date) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            """
            WITH g AS (
                SELECT p.category AS category,
                       SUM(oi.line_total) AS gross,
                       SUM(oi.quantity * oi.unit_cost) AS cogs
                FROM orders o
                JOIN order_items oi ON oi.order_id = o.order_id
                JOIN products p ON p.product_id = oi.product_id
                WHERE o.status = 'completed' AND o.order_date >= :start AND o.order_date < :end
                GROUP BY 1
            ),
            r AS (
                SELECT p.category AS category, SUM(r.amount) AS refunds
                FROM refunds r
                JOIN order_items oi ON oi.order_item_id = r.order_item_id
                JOIN products p ON p.product_id = oi.product_id
                WHERE r.status = 'approved' AND r.refunded_at >= :start AND r.refunded_at < :end
                GROUP BY 1
            )
            SELECT COALESCE(g.category, r.category) AS category,
                   COALESCE(g.gross, 0) AS gross_revenue,
                   COALESCE(g.cogs, 0) AS cogs,
                   COALESCE(r.refunds, 0) AS refunds,
                   COALESCE(g.gross, 0) - COALESCE(r.refunds, 0) AS net_revenue
            FROM g FULL OUTER JOIN r ON g.category = r.category
            ORDER BY net_revenue DESC
            """
        ),
        {"start": start, "end": end_excl},
    ).mappings().all()
    out = []
    for r in rows:
        gross = to_float(r["gross_revenue"])
        cogs = to_float(r["cogs"])
        refunds = to_float(r["refunds"])
        out.append(
            {
                "category": r["category"],
                "gross_revenue": gross,
                "cogs": cogs,
                "refunds": refunds,
                "net_revenue": gross - refunds,
                "gross_profit": gross - cogs - refunds,
            }
        )
    return out
