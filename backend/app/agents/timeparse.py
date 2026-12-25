"""Dataset-relative time phrase parsing (deterministic offline engine).

"this month" = June 2026 (latest complete month in the warehouse), not the wall clock.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from app.data.constants import (
    CURRENT_MONTH_END,
    CURRENT_MONTH_START,
    DATA_END,
    DATA_END_EXCLUSIVE,
    DATA_START,
)

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
MONTH_ALIASES: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH_RE = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)


@dataclass(frozen=True)
class Period:
    start: date
    end_excl: date
    label: str
    key: str
    kind: str = "custom"  # month | quarter | year | custom

    @property
    def end_incl(self) -> date:
        return self.end_excl - timedelta(days=1)

    @property
    def days(self) -> int:
        return (self.end_excl - self.start).days

    @property
    def is_single_month(self) -> bool:
        return self.start.day == 1 and self.end_excl == add_months(self.start, 1)


def add_months(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) + months
    return date(total // 12, total % 12 + 1, 1)


def month_period(year: int, month: int) -> Period:
    start = date(year, month, 1)
    end = add_months(start, 1)
    return Period(start, end, start.strftime("%B %Y"), f"{year:04d}-{month:02d}", "month")


def quarter_period(year: int, q: int) -> Period:
    start = date(year, 3 * (q - 1) + 1, 1)
    end = add_months(start, 3)
    return Period(start, end, f"Q{q} {year}", f"{year:04d}-Q{q}", "quarter")


def year_period(year: int) -> Period:
    start = max(date(year, 1, 1), DATA_START)
    end = min(date(year + 1, 1, 1), DATA_END_EXCLUSIVE)
    label = f"{year} YTD" if year == DATA_END.year else (str(year) if start == date(year, 1, 1) else f"{year} (from Jul)")
    return Period(start, end, label, f"{year:04d}", "year")


def latest_month() -> Period:
    return month_period(CURRENT_MONTH_START.year, CURRENT_MONTH_START.month)


def previous_month() -> Period:
    prev = add_months(CURRENT_MONTH_START, -1)
    return month_period(prev.year, prev.month)


def previous_period(period: Period) -> Period:
    """The natural preceding period of equal shape (month -> month, quarter -> quarter, else equal length)."""
    if period.kind == "month":
        prev = add_months(period.start, -1)
        return month_period(prev.year, prev.month)
    if period.kind == "quarter":
        prev = add_months(period.start, -3)
        return quarter_period(prev.year, (prev.month - 1) // 3 + 1)
    if period.kind == "year":
        return year_period(period.start.year - 1)
    n = period.days
    end = period.start
    start = end - timedelta(days=n)
    return Period(start, end, f"{start.isoformat()} to {period.start - timedelta(days=1)}", f"prev-{period.key}", "custom")


def same_period_last_year(period: Period) -> Period:
    start = date(period.start.year - 1, period.start.month, period.start.day)
    end = date(period.end_excl.year - 1, period.end_excl.month, period.end_excl.day)
    return Period(start, end, f"{period.label} (prev. year)", f"{period.key}-ly", "custom")


def _with_year(month: int, year: int | None, allow_verb_may: bool = False) -> Period | None:
    if year is None:
        # latest occurrence inside the dataset window
        y = DATA_END.year if month <= DATA_END.month else DATA_END.year - 1
        if date(y, month, 1) < date(DATA_START.year, DATA_START.month, 1):
            return None
    else:
        y = year
    return month_period(y, month)


def _quarter_year_default(q: int) -> int:
    end_month = q * 3
    y = DATA_END.year if end_month <= DATA_END.month else DATA_END.year - 1
    return y


def resolve_period(text: str | None, default: Period | None = None) -> Period | None:
    """Extract a period from free text. Returns ``default`` when no period is mentioned."""
    if not text:
        return default
    q = " " + text.lower().strip() + " "

    # ---- dataset-relative phrases -------------------------------------------------
    if re.search(r"\b(this|current)\s+month\b", q):
        return latest_month()
    if re.search(r"\b(last|previous|prior)\s+month\b", q):
        return previous_month()
    if re.search(r"\b(this|current)\s+quarter\b", q):
        return quarter_period(DATA_END.year, (CURRENT_MONTH_START.month - 1) // 3 + 1)
    if re.search(r"\b(last|previous|prior)\s+quarter\b", q):
        cur_q_start = date(DATA_END.year, 3 * ((CURRENT_MONTH_START.month - 1) // 3) + 1, 1)
        prev = add_months(cur_q_start, -3)
        return quarter_period(prev.year, (prev.month - 1) // 3 + 1)
    if re.search(r"\b(this|current)\s+year\b|\bytd\b|year[\s-]to[\s-]date", q):
        return year_period(DATA_END.year)
    if re.search(r"\b(last|previous|prior)\s+year\b", q):
        return year_period(DATA_END.year - 1)

    m = re.search(r"\b(?:last|past|trailing|previous)\s+(\d{1,2})\s+months?\b", q)
    if m:
        n = max(1, min(int(m.group(1)), 24))
        start = add_months(CURRENT_MONTH_START, -(n - 1))
        end = CURRENT_MONTH_END
        label = f"last {n} months" if n > 1 else latest_month().label
        return Period(start, end, label, f"last-{n}m", "custom")
    m = re.search(r"\b(?:last|past|trailing)\s+(\d{1,3})\s+days?\b", q)
    if m:
        n = max(1, min(int(m.group(1)), 800))
        end = DATA_END_EXCLUSIVE
        start = max(end - timedelta(days=n), DATA_START)
        return Period(start, end, f"last {n} days", f"last-{n}d", "custom")
    m = re.search(r"\b(?:last|past|trailing)\s+(\d{1,2})\s+weeks?\b", q)
    if m:
        n = max(1, min(int(m.group(1)), 60))
        end = DATA_END_EXCLUSIVE
        start = max(end - timedelta(days=7 * n), DATA_START)
        return Period(start, end, f"last {n} weeks", f"last-{n}w", "custom")
    if re.search(r"\b(yesterday|today)\b", q):
        return Period(DATA_END, DATA_END_EXCLUSIVE, "June 30, 2026", "2026-06-30", "custom")
    if re.search(r"\b(?:last|past)\s+week\b", q):
        end = DATA_END_EXCLUSIVE
        return Period(end - timedelta(days=7), end, "last 7 days", "last-week", "custom")

    # ---- explicit quarter -----------------------------------------------------------
    m = re.search(r"\bq([1-4])\s*(?:of\s*)?(\d{4})?\b", q)
    if not m:
        m2 = re.search(r"\b(first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter(?:\s+of)?(?:\s*,?\s*(\d{4}))?\b", q)
        if m2:
            word_to_q = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
            m = None
            qn = word_to_q[m2.group(1)]
            yr = int(m2.group(2)) if m2.group(2) else None
            return quarter_period(yr or _quarter_year_default(qn), qn)
    if m:
        qn = int(m.group(1))
        yr = int(m.group(2)) if m.group(2) else _quarter_year_default(qn)
        return quarter_period(yr, qn)

    # ---- explicit month (+ optional year) ---------------------------------------------
    month_matches = list(re.finditer(rf"\b{_MONTH_RE}\b(?:\s*,?\s*(\d{{4}}))?", q))
    for mm in month_matches:
        word = mm.group(1)
        year_s = mm.group(2)
        if word == "may" and not year_s:
            before = q[: mm.start()].rstrip()
            after = q[mm.end():].lstrip()
            if not re.search(r"(in|during|for|of|from)$", before) or re.match(r"(be|have|not|also|need|want|see|lead|result|cause|show|indicate|rise|fall|drop)\b", after):
                continue
        month_num = MONTH_ALIASES[word]
        period = _with_year(month_num, int(year_s) if year_s else None)
        if period:
            return period

    # ---- explicit standalone year ------------------------------------------------------
    m = re.search(r"\b(?:in|for|during|of)\s+(20\d{2})\b", q)
    if m:
        return year_period(int(m.group(1)))

    # ---- ISO date -----------------------------------------------------------------------
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", q)
    if m:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        label = f"{MONTH_NAMES[d.month - 1]} {d.day}, {d.year}"
        return Period(d, d + timedelta(days=1), label, d.isoformat(), "custom")

    return default
