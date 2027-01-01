"""Deterministic (offline) text-to-SQL for simple analytics questions.

Used when no LLM API key is configured, and as a safe fallback when the LLM planner
fails. Every generated statement still goes through the same SQL guard.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.agents.timeparse import (
    Period,
    previous_period,
    resolve_period,
    same_period_last_year,
)
from app.data.generator import PRODUCTS

METRICS: dict[str, dict[str, str]] = {
    "net_revenue": {"label": "Net revenue", "unit": "currency"},
    "gross_revenue": {"label": "Gross revenue", "unit": "currency"},
    "gross_profit": {"label": "Gross profit", "unit": "currency"},
    "refunds_total": {"label": "Approved refunds", "unit": "currency"},
    "refund_rate": {"label": "Refund rate", "unit": "percent"},
    "aov": {"label": "Average order value", "unit": "currency"},
    "orders_count": {"label": "Completed orders", "unit": "number"},
    "customers_count": {"label": "Active customers", "unit": "number"},
    "units_sold": {"label": "Units sold", "unit": "number"},
    "sessions_count": {"label": "Sessions", "unit": "number"},
    "conversion_rate": {"label": "Conversion rate", "unit": "percent"},
    "checkout_completion": {"label": "Checkout completion rate", "unit": "percent"},
    "cancellation_rate": {"label": "Cancellation rate", "unit": "percent"},
    "payment_failure_rate": {"label": "Payment failure rate", "unit": "percent"},
    "tickets_count": {"label": "Support tickets", "unit": "number"},
}

# ordered: first match wins
_METRIC_PATTERNS: list[tuple[str, str]] = [
    ("aov", r"\b(?:avg\.?|average)\s+(?:order\s+value|basket(?:\s+value)?|order\s+size)\b|\baov\b"),
    ("gross_profit", r"\bgross\s+profit\b|\bprofit\b"),
    ("gross_revenue", r"\bgross\s+(?:revenue|sales|bookings)\b"),
    ("refund_rate", r"\brefund\s+rate\b|\brate\s+of\s+refunds?\b"),
    ("checkout_completion", r"\bcheckout\s+completion(?:\s+rate)?\b|\bcheckout[\s-]+to[\s-]+purchase\b"),
    ("conversion_rate", r"\bconversion(?:\s+rate)?\b|\bconvert(?:ed|s)?\b"),
    ("payment_failure_rate", r"\b(?:payment|payments)\s+fail(?:ure|ed)?\s+rate\b|\bfailed\s+payments?\b|\bpayment\s+failures?\b"),
    ("cancellation_rate", r"\bcancell?ations?\s+(?:rate|share)\b|\bcancel(?:led)?\s+rate\b|\brate\s+of\s+cancell?ations?\b"),
    ("refunds_total", r"\brefund\s+(?:amount|total|sum)s?\b|\btotal\s+refunds?\b|\bsum\s+of\s+refunds?\b"),
    ("units_sold", r"\bunits?\s+(?:sold|shipped)\b|\bitems?\s+sold\b"),
    ("sessions_count", r"\bsessions?\s+count\b|\b(?:website\s+)?traffic\s+total\b"),
    ("orders_count", r"\bcompleted\s+orders?\b|\border\s+count\b"),
    ("net_revenue", r"\bnet\s+(?:revenue|sales)\b|\brevenue\b|\bsales\b|\bturnover\b"),
]

# Generic nouns ("orders", "customers", "refunds", ...) are only a metric when the wording
# also asks for an analytics calculation/period; otherwise "my order" or "a refund" would
# silently return a default-month count instead of an unclear-question response.
_GENERIC_METRIC_PATTERNS: list[tuple[str, str]] = [
    ("refunds_total", r"\brefund(?:s|ed|ing)?\b"),
    ("units_sold", r"\bunits?\b"),
    ("sessions_count", r"\b(?:sessions?|traffic|visits?|visitors?)\b"),
    ("tickets_count", r"\btickets?\b"),
    ("orders_count", r"\borders?\b"),
    ("customers_count", r"\b(?:customers?|buyers?)\b"),
]

_ANALYTICS_CUE = re.compile(
    r"\b(?:(?:how\s+many|how\s+much|number\s+of|count|total|sum|average|avg|mean|share|percentage|percent|"
    r"ratio|rate|compared\s+(?:to|with)|versus|vs\.?|trend|breakdown|over\s+time|monthly|weekly|daily|"
    r"quarterly|yearly|annual|top\s+\d+)|"
    r"(?:by|per|each)\s+(?:category|product|brand|region|segment|device|channel|source|month|week|day|year|quarter)|"
    r"(?:last|past)\s+\d+\s+(?:days?|weeks?|months?|years?)|"
    r"(?:in|during|for|of|on)\s+(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{4}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{4}|"
    r"q[1-4]\s+\d{4}|"
    r"(?:this|last|previous|next)\s+(?:month|quarter|year|week))\b"
)

# Personal noun phrases ("my order", "my support ticket") are not aggregate metric requests.
_PERSONAL_GENERIC_RE = re.compile(
    r"\b(?:my|our|your|his|her|their)\s+(?:[a-z]+\s+){0,2}"
    r"(?:orders?|refunds?|tickets?|customers?|buyers?|units?|sessions?)\b"
)

_DIM_PATTERNS: list[tuple[str, str]] = [
    ("category", r"\b(?:by|per|which|each)\s+(?:product\s+)?categor(?:y|ies)\b|\bcategory\s+(?:generated|had|with|drove|was|is|breakdown)\b|\bwhich\s+category\b|\bcategories?\b.*\b(?:generated|drove|revenue|sales)\b"),
    ("product", r"\b(?:which|top|best[\s-]?selling|most\s+sold|highest[\s-]?selling)\s+(?:product|item|sku)s?\b|\bby\s+product\b|\bper\s+product\b|\bproduct\s+had\b|\bwhich\s+product\b|\btop\s+\d+\s+(?:products?|items?)\b"),
    ("brand", r"\b(?:by|per|which|each)\s+brand\b|\bwhich\s+brand\b|\bbrand\s+(?:generated|had|with|drove|was)\b"),
    ("region", r"\b(?:by|per|which|each)\s+region\b|\bwhich\s+region\b|\bregion\s+(?:generated|had|with|drove|was)\b"),
    ("segment", r"\b(?:by|per|which|each)\s+(?:customer\s+)?segments?\b|\bwhich\s+segment\b|\bsegment\s+(?:generated|had|with|drove|was)\b"),
    ("device", r"\b(?:by|per|which|each)\s+device\b|\bwhich\s+device\b"),
    ("source", r"\b(?:by|per|which|each)\s+(?:traffic\s+)?source\b|\bwhich\s+source\b"),
    ("channel", r"\b(?:by|per|which|each)\s+channel\b|\bwhich\s+channel\b"),
    ("month", r"\bmonthly\b|\bby\s+month\b|\bper\s+month\b|\beach\s+month\b|\bmonth[\s-]by[\s-]month\b|\bover\s+time\b"),
    ("week", r"\bweekly\b|\bby\s+week\b|\bper\s+week\b"),
    ("day", r"\bdaily\b|\bby\s+day\b|\bper\s+day\b"),
]

DIM_LABEL = {
    "category": "Category", "product": "Product", "brand": "Brand", "region": "Region",
    "segment": "Customer segment", "device": "Device", "source": "Traffic source",
    "channel": "Channel", "month": "Month", "week": "Week", "day": "Day",
}
TIME_DIMS = {"month", "week", "day"}
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
COMPARISON_COLUMNS: tuple[str, ...] = ("value", "previous_value", "change_value", "delta_pct")

_COMPARISON_RE = re.compile(
    r"\b(?:compared?\s+(?:to|with)|versus|against|relative\s+to)\b"
    r"|(?<!\w)vs\.?(?!\w)"
    r"|در\s*مقایسه\s*با|در\s*مقایسه|نسبت\s*به|نسبت\s*با|در\s*برابر",
    re.IGNORECASE,
)
_FA_GROUP_RE = re.compile(r"به\s*تفکیک|بر\s*اساس|بر\s*حسب|برحسب|به\s*ازای|در\s*هر")


def is_comparison_question(question: str) -> bool:
    """Detect a two-period comparison wording in English or Persian."""
    return bool(_COMPARISON_RE.search(question or ""))


def is_grouped_comparison_question(question: str) -> bool:
    """True when a comparison also asks for a breakdown dimension."""
    q = _q(question)
    return detect_group(q) is not None or bool(_FA_GROUP_RE.search(question or ""))


@dataclass
class Filters:
    category: str | None = None
    product: str | None = None
    brand: str | None = None
    region: str | None = None
    segment: str | None = None
    device: str | None = None
    channel: str | None = None
    source: str | None = None

    def describe(self) -> str:
        parts = []
        for key in ("category", "product", "brand", "region", "segment", "device", "channel", "source"):
            v = getattr(self, key)
            if v:
                parts.append(f"{key}={v}")
        return ", ".join(parts)


@dataclass
class QuerySpec:
    metric: str
    metric_label: str
    unit: str
    period: Period
    mode: str  # 'value' | 'grouped' | 'ranking' | 'comparison'
    sql: str
    group: str | None = None
    comparison: Period | None = None
    limit: int | None = None
    filters: Filters = field(default_factory=Filters)
    title: str = ""
    chart_hint: str | None = None  # 'line' | 'bar' | 'comparison' | None
    notes: list[str] = field(default_factory=list)


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _q(text: str) -> str:
    return " " + text.lower().strip() + " "


def detect_metric(q: str) -> str | None:
    metric_q = _PERSONAL_GENERIC_RE.sub(" ", q)
    for key, pattern in _METRIC_PATTERNS:
        if re.search(pattern, metric_q):
            return key
    if _ANALYTICS_CUE.search(q):
        for key, pattern in _GENERIC_METRIC_PATTERNS:
            if re.search(pattern, metric_q):
                return key
    return None


def detect_group(q: str) -> str | None:
    for key, pattern in _DIM_PATTERNS:
        if re.search(pattern, q):
            return key
    return None


def detect_filters(q: str) -> Filters:
    f = Filters()
    # category (product category)
    for cat in ("Laptops", "Monitors", "Components", "Accessories", "Audio", "Storage"):
        stem = cat.lower()
        if re.search(rf"\b{stem[:-1] if stem.endswith('s') else stem}s?\b", q):
            f.category = cat
            break
    # product names (longest first so 'NovaBook Pro 14' wins over shorter overlaps)
    for p in sorted(PRODUCTS, key=lambda x: len(x.name), reverse=True):
        if p.name.lower() in q:
            f.product = p.name
            break
    if not f.product:
        for p in sorted(PRODUCTS, key=lambda x: len(x.name), reverse=True):
            if re.search(rf"\b{re.escape(p.sku.lower())}\b", q):
                f.product = p.name
                break
    if not f.product:
        for brand in ("NovaTech", "Titan", "Ledgerly", "Meridian", "Kestrel", "Volt", "Trailhead",
                      "Vantage", "Lumen", "Helix", "Intel", "Vault", "EchoWave"):
            if re.search(rf"\b{brand.lower()}\b", q):
                f.brand = brand
                break
    # region
    m = re.search(r"\b(north|south|east|west|central)\b", q)
    if m:
        f.region = m.group(1).capitalize()
    # segment
    m = re.search(r"\b(retail|smb|enterprise)\b", q)
    if m:
        f.segment = m.group(1)
    elif "small business" in q:
        f.segment = "smb"
    # device
    m = re.search(r"\b(desktop|mobile|tablet)\b", q)
    if m:
        if "mobile app" in q:
            f.channel = "mobile_app"
        f.device = m.group(1)
    # channel
    if re.search(r"\bmobile[\s-]app\b|\bapp\b", q):
        f.channel = "mobile_app"
    elif re.search(r"\bwebsite\b|\bweb\s+channel\b", q):
        f.channel = "web"
    # traffic source (events)
    for phrase, src in (
        ("paid search", "paid_search"), ("organic search", "organic_search"), ("social media", "social"),
        ("email", "email"), ("referral", "referral"), ("direct", "direct"), ("social", "social"),
    ):
        if re.search(rf"\b{re.escape(phrase)}\b", q):
            f.source = src
            break
    return f


# --------------------------------------------------------------------------- helpers
def _range(col: str, period: Period) -> str:
    return f"{col} >= {_lit(period.start.isoformat())} AND {col} < {_lit(period.end_excl.isoformat())}"


def _order_filter_sql(f: Filters) -> list[str]:
    conds: list[str] = []
    if f.category:
        conds.append(f"p.category = {_lit(f.category)}")
    if f.product:
        conds.append(f"p.name = {_lit(f.product)}")
    if f.brand:
        conds.append(f"p.brand = {_lit(f.brand)}")
    if f.region:
        conds.append(f"o.region = {_lit(f.region)}")
    if f.segment:
        conds.append(f"o.segment = {_lit(f.segment)}")
    if f.device:
        conds.append(f"o.device = {_lit(f.device)}")
    if f.channel:
        conds.append(f"o.channel = {_lit(f.channel)}")
    return conds


def _event_filters_supported(f: Filters) -> bool:
    return not any([f.category, f.product, f.brand, f.region, f.segment, f.channel])


def _event_filter_sql(f: Filters) -> list[str]:
    conds: list[str] = []
    if f.device:
        conds.append(f"w.device = {_lit(f.device)}")
    if f.source:
        conds.append(f"w.source = {_lit(f.source)}")
    return conds


def _order_dims() -> dict[str, str]:
    return {
        "category": "p.category", "product": "p.name", "brand": "p.brand",
        "region": "o.region", "segment": "o.segment", "device": "o.device", "channel": "o.channel",
        "month": "date_trunc('month', o.order_date)", "week": "date_trunc('week', o.order_date)",
        "day": "date_trunc('day', o.order_date)",
    }


def _refund_dims() -> dict[str, str]:
    return {
        "category": "p.category", "product": "p.name", "brand": "p.brand",
        "region": "o.region", "segment": "o.segment", "device": "o.device", "channel": "o.channel",
        "month": "date_trunc('month', r.refunded_at)", "week": "date_trunc('week', r.refunded_at)",
        "day": "date_trunc('day', r.refunded_at)",
    }


def _event_dims() -> dict[str, str]:
    return {
        "device": "w.device", "source": "w.source",
        "month": "date_trunc('month', w.occurred_at)", "week": "date_trunc('week', w.occurred_at)",
        "day": "date_trunc('day', w.occurred_at)",
    }


_ORDER_AGG: dict[str, str] = {
    "gross_revenue": "SUM(oi.line_total)",
    "aov": "SUM(oi.line_total) / NULLIF(COUNT(DISTINCT o.order_id), 0)",
    "orders_count": "COUNT(DISTINCT o.order_id)",
    "customers_count": "COUNT(DISTINCT o.customer_id)",
    "units_sold": "SUM(oi.quantity)",
}
_NET_METRICS = {"net_revenue", "gross_profit"}
_ORDER_LINE_FROM = (
    "FROM orders o "
    "JOIN order_items oi ON oi.order_id = o.order_id "
    "JOIN products p ON p.product_id = oi.product_id"
)
_REFUND_FROM = (
    "FROM refunds r "
    "JOIN order_items oi ON oi.order_item_id = r.order_item_id "
    "JOIN orders o ON o.order_id = r.order_id "
    "JOIN products p ON p.product_id = oi.product_id"
)


def _order_agg_expr(metric: str) -> str:
    if metric == "gross_revenue":
        return "SUM(oi.line_total)"
    if metric == "gross_profit":
        return "SUM(oi.line_total - oi.quantity * oi.unit_cost)"
    if metric == "net_revenue":
        return "SUM(oi.line_total)"
    return _ORDER_AGG[metric]


# --------------------------------------------------------------------------- builders
def _grouped_order_sql(metric: str, period: Period, group: str, f: Filters, order_dir: str, limit: int | None) -> str:
    dims = _order_dims()
    dim = dims[group]
    where = f"o.status = 'completed' AND {_range('o.order_date', period)}"
    extra = _order_filter_sql(f)
    if extra:
        where += " AND " + " AND ".join(extra)
    limit_sql = f" LIMIT {int(limit)}" if limit else ""
    order_sql = "label ASC" if group in TIME_DIMS else f"value {order_dir}, label ASC"

    if metric in _NET_METRICS:
        gexpr = _order_agg_expr(metric)
        rdim = _refund_dims()[group]
        rwhere = f"r.status = 'approved' AND {_range('r.refunded_at', period)}"
        if extra:
            rwhere += " AND " + " AND ".join(extra)
        return (
            f"WITH g AS (SELECT {dim} AS label, {gexpr} AS gv {_ORDER_LINE_FROM} WHERE {where} GROUP BY 1), "
            f"r AS (SELECT {rdim} AS label, SUM(r.amount) AS rv {_REFUND_FROM} WHERE {rwhere} GROUP BY 1) "
            f"SELECT COALESCE(g.label, r.label) AS label, ROUND(COALESCE(g.gv, 0) - COALESCE(r.rv, 0), 2) AS value "
            f"FROM g FULL OUTER JOIN r ON r.label = g.label ORDER BY {order_sql}{limit_sql}"
        )
    agg = _ORDER_AGG[metric]
    return (
        f"SELECT {dim} AS label, ROUND(COALESCE({agg}, 0), 2) AS value {_ORDER_LINE_FROM} "
        f"WHERE {where} GROUP BY 1 ORDER BY {order_sql}{limit_sql}"
    )


def _value_order_sql(metric: str, period: Period, f: Filters) -> str:
    """Single-row SELECT with alias ``value`` for order-line metrics."""
    where = f"o.status = 'completed' AND {_range('o.order_date', period)}"
    extra = _order_filter_sql(f)
    if extra:
        where += " AND " + " AND ".join(extra)
    if metric in _NET_METRICS:
        gexpr = _order_agg_expr(metric)
        rwhere = f"r.status = 'approved' AND {_range('r.refunded_at', period)}"
        if extra:
            rwhere += " AND " + " AND ".join(extra)
        return (
            f"SELECT ROUND(COALESCE(g.gv, 0) - COALESCE(r.rv, 0), 2) AS value "
            f"FROM (SELECT {gexpr} AS gv {_ORDER_LINE_FROM} WHERE {where}) g "
            f"CROSS JOIN (SELECT COALESCE(SUM(r.amount), 0) AS rv {_REFUND_FROM} WHERE {rwhere}) r"
        )
    agg = _ORDER_AGG[metric]
    return f"SELECT ROUND(COALESCE({agg}, 0), 2) AS value {_ORDER_LINE_FROM} WHERE {where}"


def _refund_total_sql(period: Period, group: str | None, f: Filters, order_dir: str, limit: int | None) -> str:
    rwhere = f"r.status = 'approved' AND {_range('r.refunded_at', period)}"
    extra = _order_filter_sql(f)
    if extra:
        rwhere += " AND " + " AND ".join(extra)
    if group:
        dim = _refund_dims()[group]
        order_sql = "label ASC" if group in TIME_DIMS else f"value {order_dir}, label ASC"
        limit_sql = f" LIMIT {int(limit)}" if limit else ""
        return (
            f"SELECT {dim} AS label, ROUND(COALESCE(SUM(r.amount), 0), 2) AS value {_REFUND_FROM} "
            f"WHERE {rwhere} GROUP BY 1 ORDER BY {order_sql}{limit_sql}"
        )
    return f"SELECT ROUND(COALESCE(SUM(r.amount), 0), 2) AS value {_REFUND_FROM} WHERE {rwhere}"


def _event_metric_expr(metric: str) -> str:
    sessions = "COUNT(DISTINCT w.session_id)"
    if metric == "conversion_rate":
        return f"ROUND(100.0 * COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'purchase') / NULLIF({sessions}, 0), 2)"
    if metric == "checkout_completion":
        return f"ROUND(100.0 * COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'purchase') / NULLIF(COUNT(DISTINCT w.session_id) FILTER (WHERE w.event_type = 'checkout_start'), 0), 2)"
    if metric == "sessions_count":
        return sessions
    raise ValueError(metric)


def _event_sql(metric: str, period: Period, group: str | None, f: Filters, order_dir: str, limit: int | None) -> str:
    where = _range("w.occurred_at", period)
    extra = _event_filter_sql(f)
    if extra:
        where += " AND " + " AND ".join(extra)
    expr = _event_metric_expr(metric)
    if group:
        dim = _event_dims()[group]
        order_sql = "label ASC" if group in TIME_DIMS else f"value {order_dir}, label ASC"
        limit_sql = f" LIMIT {int(limit)}" if limit else ""
        return f"SELECT {dim} AS label, COALESCE({expr}, 0) AS value FROM website_events w WHERE {where} GROUP BY 1 ORDER BY {order_sql}{limit_sql}"
    return f"SELECT COALESCE({expr}, 0) AS value FROM website_events w WHERE {where}"


def _cancel_sql(period: Period, group: str | None, f: Filters, order_dir: str, limit: int | None) -> str:
    if f.category or f.product or f.brand or f.source:
        return ""
    where = _range("o.order_date", period)
    conds = []
    if f.device:
        conds.append(f"o.device = {_lit(f.device)}")
    if f.region:
        conds.append(f"o.region = {_lit(f.region)}")
    if f.segment:
        conds.append(f"o.segment = {_lit(f.segment)}")
    if f.channel:
        conds.append(f"o.channel = {_lit(f.channel)}")
    if conds:
        where += " AND " + " AND ".join(conds)
    expr = "ROUND(100.0 * COUNT(*) FILTER (WHERE o.status = 'cancelled') / NULLIF(COUNT(*), 0), 2)"
    if group:
        dims = {
            "device": "o.device", "region": "o.region", "segment": "o.segment", "channel": "o.channel",
            "month": "date_trunc('month', o.order_date)", "week": "date_trunc('week', o.order_date)",
            "day": "date_trunc('day', o.order_date)",
        }
        if group not in dims:
            return ""
        order_sql = "label ASC" if group in TIME_DIMS else f"value {order_dir}, label ASC"
        limit_sql = f" LIMIT {int(limit)}" if limit else ""
        return f"SELECT {dims[group]} AS label, COALESCE({expr}, 0) AS value FROM orders o WHERE {where} GROUP BY 1 ORDER BY {order_sql}{limit_sql}"
    return f"SELECT COALESCE({expr}, 0) AS value FROM orders o WHERE {where}"


def _payment_failure_sql(period: Period, group: str | None, f: Filters, order_dir: str, limit: int | None) -> str:
    if f.category or f.product or f.brand or f.source:
        return ""
    where = _range("o.order_date", period)
    conds = []
    if f.device:
        conds.append(f"o.device = {_lit(f.device)}")
    if f.channel:
        conds.append(f"o.channel = {_lit(f.channel)}")
    if f.region:
        conds.append(f"o.region = {_lit(f.region)}")
    if f.segment:
        conds.append(f"o.segment = {_lit(f.segment)}")
    if conds:
        where += " AND " + " AND ".join(conds)
    expr = "ROUND(100.0 * COUNT(*) FILTER (WHERE pay.status = 'failed') / NULLIF(COUNT(*), 0), 2)"
    if group:
        dims = {"device": "o.device", "channel": "o.channel", "method": "pay.method"}
        if group not in dims:
            return ""
        return f"SELECT {dims[group]} AS label, COALESCE({expr}, 0) AS value FROM payments pay JOIN orders o ON o.order_id = pay.order_id WHERE {where} GROUP BY 1 ORDER BY value {order_dir}, label ASC"
    return f"SELECT COALESCE({expr}, 0) AS value FROM payments pay JOIN orders o ON o.order_id = pay.order_id WHERE {where}"


def _ticket_sql(period: Period, group: str | None, f: Filters, order_dir: str, limit: int | None) -> str:
    if f.category or f.product or f.brand or f.region or f.segment or f.device or f.channel or f.source:
        return ""
    where = _range("t.created_at", period)
    if group:
        dims = {
            "category": "t.category", "priority": "t.priority", "status": "t.status",
            "month": "date_trunc('month', t.created_at)", "week": "date_trunc('week', t.created_at)",
            "day": "date_trunc('day', t.created_at)",
        }
        if group not in dims:
            return ""
        order_sql = "label ASC" if group in TIME_DIMS else f"value {order_dir}, label ASC"
        limit_sql = f" LIMIT {int(limit)}" if limit else ""
        return f"SELECT {dims[group]} AS label, COUNT(*) AS value FROM support_tickets t WHERE {where} GROUP BY 1 ORDER BY {order_sql}{limit_sql}"
    return f"SELECT COUNT(*) AS value FROM support_tickets t WHERE {where}"


def _refund_rate_sql(period: Period, f: Filters) -> str:
    extra = _order_filter_sql(f)
    rextra = (" AND " + " AND ".join(extra)) if extra else ""
    return (
        "SELECT ROUND(100.0 * COALESCE(("
        "SELECT SUM(r.amount) "
        f"{_REFUND_FROM} WHERE r.status = 'approved' AND {_range('r.refunded_at', period)}{rextra}"
        "), 0) / NULLIF(("
        "SELECT SUM(oi.line_total) "
        f"{_ORDER_LINE_FROM} WHERE o.status = 'completed' AND {_range('o.order_date', period)}{rextra}"
        "), 0), 2) AS value"
    )


def _comparison_sql(metric: str, period: Period, prev: Period, f: Filters, group: str | None) -> str:
    """Comparison of the current and previous period for any supported (metric, group)."""
    if group:
        cur_sql = _dispatch_grouped(metric, period, group, f, "DESC", None)
        prev_sql = _dispatch_grouped(metric, prev, group, f, "DESC", None)
        return (
            f"WITH cur AS ({cur_sql}), prev AS ({prev_sql}) "
            "SELECT COALESCE(cur.label, prev.label) AS label, ROUND(COALESCE(cur.value, 0), 2) AS value, "
            "ROUND(COALESCE(prev.value, 0), 2) AS previous_value, "
            "ROUND(COALESCE(cur.value, 0) - COALESCE(prev.value, 0), 2) AS change_value, "
            "ROUND(100.0 * (COALESCE(cur.value, 0) - COALESCE(prev.value, 0)) / NULLIF(ABS(COALESCE(prev.value, 0)), 0), 2) AS delta_pct "
            "FROM cur FULL OUTER JOIN prev ON prev.label = cur.label ORDER BY label ASC"
        )
    cur_expr = _value_expr_sql(metric, period, f)  # SELECT ... AS value
    prev_expr = _value_expr_sql(metric, prev, f)
    if not cur_expr or not prev_expr:
        return ""
    return (
        f"WITH cur AS ({cur_expr}), prev AS ({prev_expr}) "
        "SELECT cur.value AS value, prev.value AS previous_value, "
        "ROUND(cur.value - prev.value, 2) AS change_value, "
        "ROUND(100.0 * (cur.value - prev.value) / NULLIF(ABS(prev.value), 0), 2) AS delta_pct "
        "FROM cur CROSS JOIN prev"
    )


def _value_expr_sql(metric: str, period: Period, f: Filters) -> str:
    """Any ungrouped metric as a single-row SELECT with alias value."""
    if metric in {"net_revenue", "gross_revenue", "gross_profit", "aov", "orders_count", "customers_count", "units_sold"}:
        return _value_order_sql(metric, period, f)
    if metric == "refunds_total":
        return _refund_total_sql(period, None, f, "DESC", None)
    if metric == "refund_rate":
        return _refund_rate_sql(period, f)
    if metric in {"conversion_rate", "checkout_completion", "sessions_count"}:
        if not _event_filters_supported(f):
            return ""
        return _event_sql(metric, period, None, f, "DESC", None)
    if metric == "cancellation_rate":
        return _cancel_sql(period, None, f, "DESC", None)
    if metric == "payment_failure_rate":
        return _payment_failure_sql(period, None, f, "DESC", None)
    if metric == "tickets_count":
        return _ticket_sql(period, None, f, "DESC", None)
    return ""


def _dispatch_grouped(metric: str, period: Period, group: str, f: Filters, order_dir: str, limit: int | None) -> str:
    if metric in _ORDER_AGG or metric in _NET_METRICS:
        return _grouped_order_sql(metric, period, group, f, order_dir, limit)
    if metric == "refunds_total":
        return _refund_total_sql(period, group, f, order_dir, limit)
    if metric in {"conversion_rate", "checkout_completion", "sessions_count"}:
        if not _event_filters_supported(f) or group not in _event_dims():
            return ""
        return _event_sql(metric, period, group, f, order_dir, limit)
    if metric == "cancellation_rate":
        return _cancel_sql(period, group, f, order_dir, limit)
    if metric == "payment_failure_rate":
        return _payment_failure_sql(period, group, f, order_dir, limit)
    if metric == "tickets_count":
        return _ticket_sql(period, group, f, order_dir, limit)
    return ""


def _extract_comparison(q: str, period: Period) -> Period | None:
    m = re.search(r"\b(?:compared\s+(?:to|with)|versus|against|vs\.?)\s+(.+?)[?.!]*\s*$", q)
    if m:
        tail = m.group(1)
        comp = resolve_period(tail)
        if comp and comp != period:
            return comp
        return None
    if re.search(r"\bmonth[\s-]+over[\s-]+month\b|\bmom\b", q):
        prev = previous_period(period)
        return prev if prev != period else None
    if re.search(r"\byear[\s-]+over[\s-]+year\b|\byoy\b", q):
        return same_period_last_year(period)
    if re.search(r"\bquarter[\s-]+over[\s-]+quarter\b|\bqoq\b", q):
        prev = previous_period(period)
        return prev if prev != period else None
    return None


def build_query_spec(question: str, default_period: Period | None = None) -> QuerySpec | None:
    """Map a simple factual question to a guarded-SQL spec. Returns None when unmappable."""
    q = _q(question)
    metric = detect_metric(q)
    if not metric:
        return None
    meta = METRICS[metric]
    f = detect_filters(q)
    group = detect_group(q)
    period = resolve_period(question, default=default_period)
    if period is None:
        return None
    if period.start > date(2026, 6, 30):
        return None

    comparison = _extract_comparison(q, period) if metric not in {"refund_rate"} else None
    # labels & ranking
    top_n: int | None = None
    m_top = re.search(r"\btop\s+(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b", q)
    if m_top:
        raw = m_top.group(1)
        top_n = int(raw) if raw.isdigit() else _NUMBER_WORDS.get(raw, 1)
    is_ranking = bool(re.search(r"\b(which|who|top|best[\s-]?selling|highest|most|largest|biggest|lowest|least)\b", q)) and group is not None

    # group "method" support
    if metric == "payment_failure_rate" and re.search(r"\bby\s+payment\s+method\b|\bby\s+method\b", q):
        group = "method"

    if comparison is not None and metric != "refund_rate":
        if group is None:
            sql = _comparison_sql(metric, period, comparison, f, None)
            if sql:
                title = f"{meta['label']} — {period.label} vs {comparison.label}"
                return QuerySpec(
                    metric=metric, metric_label=meta["label"], unit=meta["unit"], period=period,
                    comparison=comparison, mode="comparison", sql=sql, filters=f, title=title,
                    chart_hint="comparison",
                )
        elif (metric in _ORDER_AGG or metric in _NET_METRICS or metric == "refunds_total") and group in _order_dims():
            sql = _comparison_sql(metric, period, comparison, f, group)
            if sql:
                title = f"{meta['label']} by {DIM_LABEL[group].lower()} — {period.label} vs {comparison.label}"
                return QuerySpec(
                    metric=metric, metric_label=meta["label"], unit=meta["unit"], period=period,
                    comparison=comparison, mode="comparison", group=group, sql=sql, filters=f,
                    title=title, chart_hint="comparison_grouped",
                )
        # other comparison combinations fall through to a plain period query

    if group is not None:
        is_time = group in TIME_DIMS
        limit: int | None = None
        mode = "grouped"
        order_dir = "DESC"
        if is_ranking and not is_time:
            limit = top_n if (top_n and top_n > 1) else 1
            mode = "ranking" if limit == 1 else "grouped"
        elif group in {"product", "brand"}:
            limit = 10
        elif group in {"category", "region", "segment", "device", "source", "channel", "month", "week", "day"}:
            limit = None
        sql = _dispatch_grouped(metric, period, group, f, order_dir, limit)
        if not sql:
            return None
        if is_time:
            title = f"{meta['label']} by {DIM_LABEL[group].lower()} — {period.label}"
            chart_hint = "line"
        else:
            title = f"{meta['label']} by {DIM_LABEL[group].lower()} — {period.label}"
            chart_hint = "bar"
        notes = []
        if f.category and group != "category":
            notes.append(f"Category filter: {f.category}")
        return QuerySpec(
            metric=metric, metric_label=meta["label"], unit=meta["unit"], period=period,
            mode=mode, sql=sql, group=group, limit=limit, filters=f, title=title,
            chart_hint=chart_hint, notes=notes,
        )

    # simple single value
    sql = _value_expr_sql(metric, period, f)
    if not sql:
        return None
    label = meta["label"]
    title = f"{label} — {period.label}"
    return QuerySpec(
        metric=metric, metric_label=meta["label"], unit=meta["unit"], period=period,
        mode="value", sql=sql, filters=f, title=title,
    )
