"""Tests for deterministic weekly anomaly detection (no LLM, seeded warehouse)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.db import engine
from app.services.anomalies import (
    _weekly_points,
    detect_weekly_anomalies,
    get_anomalies_between,
    get_alerts_between,
)

BASE_WEEK = date(2026, 1, 5)  # Monday


def _points(metric: str, rates: list[float]) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    for idx, rate in enumerate(rates):
        week_start = BASE_WEEK + timedelta(days=7 * idx)
        point: dict[str, Any] = {
            "week_start": week_start,
            "week_end": week_start + timedelta(days=6),
            "refund_mature": True,
            "total_orders": 200,
            "payments": 200,
            "gross_revenue": 100_000.0,
            "cancellation_rate": None,
            "payment_failure_rate": None,
            "refund_rate": None,
        }
        point[metric] = rate
        points.append(point)
    return points


def test_single_week_spike_is_flagged_after_min_history() -> None:
    baseline = [3.0, 4.0, 5.0, 4.0, 3.0, 5.0, 4.0, 4.0, 3.5, 4.5]
    points = _points("cancellation_rate", baseline + [12.0])
    alerts = detect_weekly_anomalies(points)
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["metric"] == "cancellation_rate"
    assert alert["week_start"] == (BASE_WEEK + timedelta(days=70)).isoformat()
    assert alert["value"] == 12.0 and alert["baseline_weeks"] == 10
    assert alert["z_score"] >= 4.0 and alert["severity"] == "critical"
    assert alert["kind"] == "single_week" and alert["sustained"] is False


def test_fewer_than_eight_prior_weeks_never_alert() -> None:
    assert detect_weekly_anomalies(_points("cancellation_rate", [4.0] * 7 + [20.0])) == []
    alerts = detect_weekly_anomalies(_points("cancellation_rate", [4.0] * 8 + [20.0]))
    assert len(alerts) == 1 and alerts[0]["baseline_weeks"] == 8


def test_sustained_two_week_elevation_is_flagged() -> None:
    # Both weeks have 3.0 <= z < 3.5, so neither is a single-week cancellation
    # spike (threshold 3.5); together they trigger the sustained rule (3.0).
    baseline = [3.5, 4.5] * 5
    alerts = detect_weekly_anomalies(_points("cancellation_rate", baseline + [5.7, 6.4]))
    assert len(alerts) == 2
    assert {a["week_start"] for a in alerts} == {
        (BASE_WEEK + timedelta(days=70)).isoformat(),
        (BASE_WEEK + timedelta(days=77)).isoformat(),
    }
    assert all(a["kind"] == "sustained" and a["sustained"] is True for a in alerts)
    assert all(a["severity"] == "warning" for a in alerts)
    assert all(3.0 <= a["z_score"] < 3.5 for a in alerts)


def test_refund_rate_needs_a_stronger_single_week_spike() -> None:
    baseline = [0.5, 2.5, 0.5, 2.5, 0.5, 2.5, 0.5, 2.5]  # mean 1.5, std ~1.07
    assert detect_weekly_anomalies(_points("refund_rate", baseline + [6.0])) == []  # z ~4.2 < 5.0

    cancel_alerts = detect_weekly_anomalies(_points("cancellation_rate", baseline + [6.0]))
    assert len(cancel_alerts) == 1 and cancel_alerts[0]["metric"] == "cancellation_rate"

    refund_alerts = detect_weekly_anomalies(_points("refund_rate", baseline + [7.5]))
    assert len(refund_alerts) == 1 and refund_alerts[0]["metric"] == "refund_rate"
    assert refund_alerts[0]["z_score"] >= 5.0


def test_low_volume_weeks_are_ignored() -> None:
    points = _points("cancellation_rate", [4.0, 5.0, 4.0, 5.0, 4.0, 5.0, 4.0, 5.0, 50.0])
    points[-1]["total_orders"] = 20  # below MIN_ORDERS
    assert detect_weekly_anomalies(points) == []


def test_immature_refund_weeks_are_not_scored() -> None:
    baseline = [1.0, 2.0] * 5
    points = _points("refund_rate", baseline + [30.0])
    points[-1]["refund_mature"] = False
    assert detect_weekly_anomalies(points) == []


def test_seeded_refund_rate_is_order_week_cohort() -> None:
    with engine.connect() as conn:
        points = {p["week_start"]: p for p in _weekly_points(conn)}
        expected = conn.execute(
            text(
                """
                SELECT SUM(r.amount)
                FROM orders o
                JOIN refunds r ON r.order_id = o.order_id
                WHERE o.status = 'completed' AND r.status = 'approved'
                  AND o.order_date >= :start AND o.order_date < :end
                """
            ),
            {"start": date(2026, 6, 1), "end": date(2026, 6, 8)},
        ).scalar_one()

    week = points[date(2026, 6, 1)]
    assert week["refund_mature"] is True
    assert week["refunds"] == pytest.approx(float(expected), abs=0.01)
    assert week["refund_rate"] == pytest.approx(float(expected) / week["gross_revenue"] * 100.0, abs=0.005)
    # The most recent complete weeks have not closed their 15-day refund window.
    assert points[date(2026, 6, 15)]["refund_mature"] is False
    assert points[date(2026, 6, 22)]["refund_mature"] is False


def test_seeded_warehouse_flags_june_2026_only() -> None:
    window_start, window_end = date(2026, 6, 1), date(2026, 6, 30)
    with engine.connect() as conn:
        june, immature_weeks = get_anomalies_between(conn, window_start, window_end)
        normal_periods = [
            (date(2024, 7, 1), date(2024, 12, 31)),
            (date(2025, 1, 1), date(2025, 12, 31)),
            (date(2026, 1, 1), date(2026, 5, 31)),
        ]
        normal_reports = [get_anomalies_between(conn, s, e) for s, e in normal_periods]
        june_alerts_only = get_alerts_between(conn, window_start, window_end)

    assert june_alerts_only == june
    assert normal_reports == [([], []), ([], []), ([], [])]
    assert {(a["metric"], a["week_start"]) for a in june} == {
        ("payment_failure_rate", "2026-06-01"),
        ("payment_failure_rate", "2026-06-15"),
        ("refund_rate", "2026-06-01"),
        ("refund_rate", "2026-06-08"),
    }
    assert immature_weeks == [
        {"week_start": "2026-06-15", "week_end": "2026-06-21", "reason": "refund_maturity"},
        {"week_start": "2026-06-22", "week_end": "2026-06-28", "reason": "refund_maturity"},
        {"week_start": "2026-06-29", "week_end": "2026-07-05", "reason": "partial_week"},
    ]
    for alert in june:
        assert window_start.isoformat() <= alert["week_start"] <= alert["week_end"] <= window_end.isoformat()
        assert alert["value"] > alert["baseline_mean"] > 0
        assert alert["z_score"] >= 3.0 and alert["delta_pp"] > 0
        assert alert["severity"] in {"warning", "critical"}
        assert alert["kind"] in {"single_week", "sustained"}
