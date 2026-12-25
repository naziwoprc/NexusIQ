"""Number formatting shared by the API and the Copilot answers."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any


def to_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def round2(value: Any) -> float:
    return float(Decimal(str(to_float(value))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def format_money(value: Any, *, cents: bool = True) -> str:
    v = to_float(value)
    sign = "-" if v < 0 else ""
    v = abs(v)
    if cents:
        return f"{sign}${v:,.2f}"
    return f"{sign}${v:,.0f}"


def format_number(value: Any, decimals: int = 0) -> str:
    v = to_float(value)
    if decimals <= 0:
        return f"{v:,.0f}"
    return f"{v:,.{decimals}f}"


def format_percent(value: Any, decimals: int = 2) -> str:
    """Format a percentage value that is already expressed in percent points (1.72 -> '1.72%')."""
    return f"{to_float(value):.{decimals}f}%"


def format_signed_percent(value: Any, decimals: int = 1) -> str:
    v = to_float(value)
    return f"{v:+.{decimals}f}%"


def pct_change(current: Any, previous: Any) -> float | None:
    cur, prev = to_float(current), to_float(previous)
    if prev == 0:
        return None
    return round((cur - prev) / abs(prev) * 100.0, 2)


def share(part: Any, whole: Any) -> float:
    p, w = to_float(part), to_float(whole)
    if w == 0:
        return 0.0
    return round(p / w * 100.0, 2)
