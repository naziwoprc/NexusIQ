"""Weekly anomaly detection for cancellation, refund and payment-failure rates.

Deterministic, no LLM. Every complete Monday-Sunday week is compared with the
mean and sample standard deviation of the prior complete weeks:

  z = (week_rate - mean(prior weeks)) / stdev(prior weeks)

Method frozen after tuning on synthetic seeds 1-10 (see README):
  * baseline is mean/std over at most the previous 52 valid weeks;
  * at least 8 prior valid weeks are required before any alert can fire;
  * previously flagged weeks stay in the baseline (removing them tightened the
    baseline and increased false alerts);
  * median/MAD was tested and rejected (weekly payment-failure rates are skewed,
    so MAD collapses and normal high weeks looked like 10+ sigma outliers);
  * single-week thresholds: 3.5 sigma cancellation, 3.0 payment failure,
    5.0 refund; two adjacent weeks at >= 3.0 sigma are a sustained shift;
  * a week needs a minimum denominator (orders / payments / gross revenue).

Refund rate is cohort-aligned: approved refunds of the orders placed in a week
divided by the gross revenue of the completed orders placed in that same week.
It is not bucketed by refunded_at. Because a refund can arrive up to 15 days
after purchase, the most recent complete weeks are marked immature
(``refund_mature=False``) and excluded from refund scoring until their refund
window has closed. Partial calendar weeks at the data-window edges are listed
separately and never evaluated.
"""
from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.data.constants import DATA_END, DATA_START
from app.services.formatting import round2, to_float

METRIC_ORDER = ("cancellation_rate", "refund_rate", "payment_failure_rate")

# Frozen thresholds selected on seeds 1-10 (false-alert cap <= 1 per seed).
SINGLE_WEEK_Z: dict[str, float] = {
    "cancellation_rate": 3.5,
    "refund_rate": 5.0,
    "payment_failure_rate": 3.0,
}
SUSTAINED_WEEK_Z = 3.0

# Minimum prior complete weeks before alerts are allowed, and the longest
# lookback used for the prior-weeks baseline.
MIN_BASELINE_WEEKS = 8
BASELINE_WINDOW_WEEKS = 52

# Volume floors so tiny denominators cannot produce a huge percentage.
MIN_ORDERS = 100
MIN_PAYMENTS = 100
MIN_GROSS_REVENUE = 50_000.0

# Severity cutoff for an alert.
CRITICAL_Z = 4.0

# Normal orders can request a refund up to 12 days after purchase and approval
# can take up to 38 hours. 15 days is therefore the full refund observation
# window for an order cohort.
REFUND_MATURITY_DAYS = 15


def _complete_week_starts() -> list[date]:
    """Every complete Monday-Sunday week wholly inside [DATA_START, DATA_END]."""
    first = DATA_START - timedelta(days=DATA_START.weekday())
    if first < DATA_START:
        first += timedelta(days=7)
    last = DATA_END - timedelta(days=DATA_END.weekday())
    out: list[date] = []
    cur = first
    while cur + timedelta(days=6) <= DATA_END:
        out.append(cur)
        cur += timedelta(days=7)
    return out


def _partial_weeks() -> list[tuple[date, date]]:
    """Calendar weeks at the data-window edges that are only partially observed."""
    weeks = _complete_week_starts()
    if not weeks:
        return []
    out: list[tuple[date, date]] = []
    leading_start = DATA_START - timedelta(days=DATA_START.weekday())
    if leading_start < weeks[0]:
        out.append((leading_start, leading_start + timedelta(days=6)))
    trailing_start = DATA_END - timedelta(days=DATA_END.weekday())
    last_complete_end = weeks[-1] + timedelta(days=6)
    if last_complete_end < DATA_END:
        out.append((trailing_start, trailing_start + timedelta(days=6)))
    return out


def _weekly_points(conn: Connection) -> list[dict[str, Any]]:
    """Load per-week counts/amounts and derive the three operational rates."""
    weeks = _complete_week_starts()
    if not weeks:
        return []
    start = weeks[0]
    end_excl = weeks[-1] + timedelta(days=7)

    order_rows = conn.execute(
        text(
            """
            WITH order_weeks AS (
                SELECT date_trunc('week', (o.order_date AT TIME ZONE 'UTC'))::date AS week_start,
                       COUNT(*) AS total_orders,
                       COUNT(*) FILTER (WHERE o.status = 'cancelled') AS cancelled_orders
                FROM orders o
                WHERE o.order_date >= :start AND o.order_date < :end
                GROUP BY 1
            ),
            payment_weeks AS (
                SELECT date_trunc('week', (o.order_date AT TIME ZONE 'UTC'))::date AS week_start,
                       COUNT(*) AS payments,
                       COUNT(*) FILTER (WHERE p.status = 'failed') AS failed_payments
                FROM payments p
                JOIN orders o ON o.order_id = p.order_id
                WHERE o.order_date >= :start AND o.order_date < :end
                GROUP BY 1
            )
            SELECT ow.week_start,
                   ow.total_orders,
                   ow.cancelled_orders,
                   pw.payments,
                   pw.failed_payments
            FROM order_weeks ow
            JOIN payment_weeks pw ON pw.week_start = ow.week_start
            ORDER BY ow.week_start
            """
        ),
        {"start": start, "end": end_excl},
    ).mappings().all()

    refund_rows = conn.execute(
        text(
            """
            WITH gross_weeks AS (
                SELECT date_trunc('week', (o.order_date AT TIME ZONE 'UTC'))::date AS week_start,
                       SUM(oi.line_total) AS gross_revenue
                FROM orders o
                JOIN order_items oi ON oi.order_id = o.order_id
                WHERE o.status = 'completed' AND o.order_date >= :start AND o.order_date < :end
                GROUP BY 1
            ),
            refund_weeks AS (
                SELECT date_trunc('week', (o.order_date AT TIME ZONE 'UTC'))::date AS week_start,
                       SUM(r.amount) AS refunds
                FROM orders o
                JOIN refunds r ON r.order_id = o.order_id
                WHERE o.status = 'completed'
                  AND r.status = 'approved'
                  AND o.order_date >= :start AND o.order_date < :end
                GROUP BY 1
            )
            SELECT COALESCE(g.week_start, r.week_start) AS week_start,
                   COALESCE(g.gross_revenue, 0) AS gross_revenue,
                   COALESCE(r.refunds, 0) AS refunds
            FROM gross_weeks g
            FULL OUTER JOIN refund_weeks r ON r.week_start = g.week_start
            ORDER BY 1
            """
        ),
        {"start": start, "end": end_excl},
    ).mappings().all()

    order_map = {r["week_start"]: r for r in order_rows}
    refund_map = {r["week_start"]: r for r in refund_rows}

    points: list[dict[str, Any]] = []
    for week_start in weeks:
        o = order_map.get(week_start, {})
        r = refund_map.get(week_start, {})
        total_orders = int(o.get("total_orders") or 0)
        cancelled_orders = int(o.get("cancelled_orders") or 0)
        payments = int(o.get("payments") or 0)
        failed_payments = int(o.get("failed_payments") or 0)
        gross_revenue = to_float(r.get("gross_revenue"))
        refunds = to_float(r.get("refunds"))
        week_end = week_start + timedelta(days=6)
        points.append(
            {
                "week_start": week_start,
                "week_end": week_end,
                "refund_mature": week_end + timedelta(days=REFUND_MATURITY_DAYS) <= DATA_END,
                "total_orders": total_orders,
                "cancelled_orders": cancelled_orders,
                "payments": payments,
                "failed_payments": failed_payments,
                "gross_revenue": gross_revenue,
                "refunds": refunds,
                "cancellation_rate": (cancelled_orders / total_orders * 100.0) if total_orders else None,
                "payment_failure_rate": (failed_payments / payments * 100.0) if payments else None,
                "refund_rate": (refunds / gross_revenue * 100.0) if gross_revenue else None,
            }
        )
    return points


def _volume_ok(point: dict[str, Any], metric: str) -> bool:
    if metric == "cancellation_rate":
        return int(point.get("total_orders") or 0) >= MIN_ORDERS
    if metric == "payment_failure_rate":
        return int(point.get("payments") or 0) >= MIN_PAYMENTS
    if metric == "refund_rate":
        return bool(point.get("refund_mature", True)) and to_float(point.get("gross_revenue")) >= MIN_GROSS_REVENUE
    return False


def detect_weekly_anomalies(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Score weekly observations against prior weeks and return upward-rate alerts."""
    alerts: list[dict[str, Any]] = []

    for metric in METRIC_ORDER:
        values: list[float | None] = []
        for point in points:
            value = point.get(metric)
            if value is None or not _volume_ok(point, metric):
                values.append(None)
            else:
                values.append(float(value))

        zs: list[float | None] = []
        stats: list[tuple[float, float, int] | None] = []
        for idx, value in enumerate(values):
            window = values[max(0, idx - BASELINE_WINDOW_WEEKS):idx]
            history = [v for v in window if v is not None]
            if value is None or len(history) < MIN_BASELINE_WEEKS:
                zs.append(None)
                stats.append(None)
                continue
            mean = statistics.fmean(history)
            std = statistics.stdev(history) if len(history) > 1 else 0.0
            if std > 0:
                z = (value - mean) / std
            else:
                z = 99.0 if value > mean else 0.0
            zs.append(z)
            stats.append((mean, std, len(history)))

        single_threshold = SINGLE_WEEK_Z[metric]
        for idx, point in enumerate(points):
            z = zs[idx]
            stat = stats[idx]
            if z is None or stat is None:
                continue
            neighbors = [
                zs[j]
                for j in (idx - 1, idx + 1)
                if 0 <= j < len(zs) and zs[j] is not None
            ]
            sustained = z >= SUSTAINED_WEEK_Z and any(nz >= SUSTAINED_WEEK_Z for nz in neighbors)
            single = z >= single_threshold
            if not single and not sustained:
                continue

            mean, std, baseline_weeks = stat
            value = float(point[metric])
            alerts.append(
                {
                    "week_start": point["week_start"].isoformat(),
                    "week_end": point["week_end"].isoformat(),
                    "metric": metric,
                    "value": round2(value),
                    "baseline_mean": round2(mean),
                    "baseline_std": round2(std),
                    "baseline_weeks": baseline_weeks,
                    "z_score": round(z, 2),
                    "delta_pp": round2(value - mean),
                    "severity": "critical" if z >= CRITICAL_Z else "warning",
                    "kind": "sustained" if sustained else "single_week",
                    "sustained": sustained,
                }
            )

    metric_rank = {metric: idx for idx, metric in enumerate(METRIC_ORDER)}
    alerts.sort(key=lambda a: (a["week_start"], -metric_rank[a["metric"]]), reverse=True)
    return alerts


def _immature_weeks(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for point in points:
        if point.get("refund_mature", True):
            continue
        out.append(
            {
                "week_start": point["week_start"].isoformat(),
                "week_end": point["week_end"].isoformat(),
                "reason": "refund_maturity",
            }
        )
    for week_start, week_end in _partial_weeks():
        out.append(
            {
                "week_start": week_start.isoformat(),
                "week_end": week_end.isoformat(),
                "reason": "partial_week",
            }
        )
    out.sort(key=lambda w: (w["week_start"], w["reason"]))
    return out


def get_anomalies_between(
    conn: Connection, start: date, end_incl: date
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Alerts and incomplete weeks overlapping the inclusive [start, end_incl] period."""
    points = _weekly_points(conn)
    alerts = detect_weekly_anomalies(points)
    immature = _immature_weeks(points)
    start_iso, end_iso = start.isoformat(), end_incl.isoformat()
    alerts = [a for a in alerts if a["week_start"] <= end_iso and a["week_end"] >= start_iso]
    immature = [w for w in immature if w["week_start"] <= end_iso and w["week_end"] >= start_iso]
    return alerts, immature


def get_alerts_between(conn: Connection, start: date, end_incl: date) -> list[dict[str, Any]]:
    """All alerts for weeks overlapping the inclusive [start, end_incl] period."""
    return get_anomalies_between(conn, start, end_incl)[0]
