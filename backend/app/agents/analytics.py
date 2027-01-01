"""Analytics agent: answers simple questions with ONE guarded SQL query.

Offline mode maps the question to a SQL template (`offline_sql.build_query_spec`).
LLM mode asks the model for SQL, checks it with the static guard, executes it on the
read-only connection and retries with the error message when validation fails. Any
LLM failure falls back to the offline path.
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.exc import DBAPIError

from app.agents import offline_sql as off
from app.agents.llm import LLMError, UsageTracker, llm_json
from app.agents.prompts import SQL_SYSTEM, render_sql_user
from app.agents.router import detect_language
from app.agents.timeparse import Period, latest_month
from app.config import settings
from app.services.formatting import format_money, format_number, format_percent, format_signed_percent
from app.sqlguard.executor import QueryExecutionError, execute_sql
from app.sqlguard.guard import GuardError, validate_sql

DEFINITIONS: dict[str, str] = {
    "net_revenue": "Net revenue = gross revenue from completed orders (by order date) minus approved refunds (by refund approval date).",
    "gross_revenue": "Gross revenue = sum of line totals on completed orders, attributed to the order date; refunds are not deducted.",
    "gross_profit": "Gross profit = gross revenue − cost of goods sold (historical unit cost at sale time) − approved refunds.",
    "refunds_total": "Approved refunds are attributed to the date the refund was approved (refunded_at), not the order date.",
    "refund_rate": "Refund rate = approved refunds ÷ gross revenue from completed orders in the period.",
    "aov": "Average order value = gross revenue ÷ completed orders (refunds are not deducted).",
    "orders_count": "Completed orders = orders with status 'completed' placed in the period.",
    "customers_count": "Active customers = distinct customers with at least one completed order in the period.",
    "units_sold": "Units sold = sum of item quantities on completed orders.",
    "sessions_count": "Sessions = distinct session_id values seen in website_events during the period.",
    "conversion_rate": "Conversion rate = sessions that contain a purchase event ÷ all sessions in the period.",
    "checkout_completion": "Checkout completion rate = purchase sessions ÷ sessions that started checkout.",
    "cancellation_rate": "Cancellation rate = cancelled orders ÷ all orders placed in the period.",
    "payment_failure_rate": "Payment failure rate = failed payments ÷ all payments on orders placed in the period.",
    "tickets_count": "Support tickets created in the period.",
}


def fmt_value(unit: str, value: Any) -> str:
    if value is None:
        return "n/a"
    if unit == "currency":
        return format_money(value)
    if unit == "percent":
        return format_percent(value)
    v = float(value)
    return format_number(v, 0 if abs(v - round(v)) < 1e-9 else 2)


def _period_dict(p: Period | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {"label": p.label, "start": p.start.isoformat(), "end": p.end_incl.isoformat(), "key": p.key, "kind": p.kind}


def _format_label(group: str | None, value: Any) -> str:
    if isinstance(value, str) and group in off.TIME_DIMS:
        try:
            from datetime import date

            d = date.fromisoformat(value[:10])
        except ValueError:
            return value
        if group == "month":
            return d.strftime("%b %Y")
        if group == "week":
            return f"Week of {d.strftime('%b %d')}"
        return d.strftime("%b %d")
    return str(value)


def _chart(chart_id: str, title: str, ctype: str, unit: str, data: list[dict[str, Any]], series: list[dict[str, str]], **extra: Any) -> dict[str, Any]:
    out = {"id": chart_id, "title": title, "type": ctype, "unit": unit, "x_key": "label", "data": data, "series": series}
    out.update(extra)
    return out


def _offline_chart(spec: off.QuerySpec, rows: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, Any]:
    """Build the chart spec and (for single-value results) the scalar value."""
    unit = spec.unit
    if spec.mode == "value":
        return None, (rows[0].get("value") if rows else None)
    if spec.mode == "comparison":
        if len(rows) != 1:
            return None, None
        r = rows[0]
        data = [
            {"label": spec.period.label, "value": r.get("value")},
            {"label": spec.comparison.label if spec.comparison else "Previous", "value": r.get("previous_value")},
        ]
        chart = _chart(
            "analytics_main", spec.title, "bar", unit, data, [{"key": "value", "label": spec.metric_label}],
            delta_pct=r.get("delta_pct"), change=r.get("change_value"),
        )
        return chart, None
    if spec.mode == "comparison_grouped":
        data = []
        for r in rows:
            data.append(
                {
                    "label": _format_label(spec.group, r.get("label")),
                    "current": r.get("value"),
                    "previous": r.get("previous_value"),
                    "change": r.get("change_value"),
                    "delta_pct": r.get("delta_pct"),
                }
            )
        data.sort(key=lambda d: (d["current"] is None, -(d["current"] or 0)))
        chart = _chart(
            "analytics_main", spec.title, "comparison", unit, data,
            [
                {"key": "current", "label": spec.period.label},
                {"key": "previous", "label": spec.comparison.label if spec.comparison else "Previous"},
            ],
        )
        return chart, None

    # grouped / ranking
    data = []
    for r in rows:
        data.append({"label": _format_label(spec.group, r.get("label")), "value": r.get("value"), "raw_label": r.get("label")})
    if spec.group in off.TIME_DIMS:
        data.sort(key=lambda d: str(d["raw_label"]))
        ctype = "line"
    else:
        ctype = "bar"
    data = [{k: v for k, v in d.items() if k != "raw_label"} for d in data]
    return _chart("analytics_main", spec.title, ctype, unit, data, [{"key": "value", "label": spec.metric_label}]), None


def _answer_markdown(spec: off.QuerySpec, rows: list[dict[str, Any]], scalar: Any, chart: dict[str, Any] | None) -> str:
    unit, label, period = spec.unit, spec.metric_label, spec.period
    lines: list[str] = []
    if spec.mode == "value":
        lines.append(f"**{label} — {period.label}: {fmt_value(unit, scalar)}.**")
    elif spec.mode == "comparison" and len(rows) == 1:
        r = rows[0]
        comp = spec.comparison.label if spec.comparison else "previous period"
        dp = r.get("delta_pct")
        change = r.get("change_value")
        direction = "up" if (change or 0) > 0 else ("down" if (change or 0) < 0 else "flat")
        lines.append(
            f"**{label} in {period.label} was {fmt_value(unit, r.get('value'))}, {direction} from "
            f"{fmt_value(unit, r.get('previous_value'))} in {comp}"
            + (f" ({format_signed_percent(dp)})." if dp is not None else ".")
        )
        if unit == "percent" and change is not None:
            lines.append(f"Change: {float(change):+.2f} percentage points.")
        else:
            lines.append(f"Change: {fmt_value(unit, change)}.")
    elif spec.mode == "comparison_grouped":
        comp = spec.comparison.label if spec.comparison else "previous period"
        lines.append(f"**{label} by {off.DIM_LABEL.get(spec.group or '', spec.group or '')} — {period.label} vs {comp}.**")
        ordered = sorted(rows, key=lambda r: -(r.get("value") or 0))
        for r in ordered[:8]:
            dp = r.get("delta_pct")
            seg = f"{fmt_value(unit, r.get('value'))} vs {fmt_value(unit, r.get('previous_value'))}"
            if dp is not None:
                seg += f" ({format_signed_percent(dp)})"
            lines.append(f"- **{_format_label(spec.group, r.get('label'))}:** {seg}")
        if len(ordered) > 8:
            lines.append(f"- …and {len(ordered) - 8} more rows (see the table).")
    elif spec.mode == "ranking" and rows:
        dim = off.DIM_LABEL.get(spec.group or "", spec.group or "item").lower()
        top = rows[0]
        verb = "highest" if spec.group not in ("product",) else "highest"
        lines.append(f"**{_format_label(spec.group, top.get('label'))}** had the {verb} {label.lower()} in {period.label}: **{fmt_value(unit, top.get('value'))}**.")
        if len(rows) > 1:
            for i, r in enumerate(rows[1:6], start=2):
                lines.append(f"{i}. {_format_label(spec.group, r.get('label'))}: {fmt_value(unit, r.get('value'))}")
    elif spec.mode == "grouped":
        dim = off.DIM_LABEL.get(spec.group or "", spec.group or "").lower()
        lines.append(f"**{label} by {dim} — {period.label}.**")
        ordered = sorted(rows, key=lambda r: -(r.get("value") or 0)) if spec.group not in off.TIME_DIMS else rows
        for r in ordered[:8]:
            lines.append(f"- **{_format_label(spec.group, r.get('label'))}:** {fmt_value(unit, r.get('value'))}")
        if len(ordered) > 8:
            lines.append(f"- …and {len(ordered) - 8} more rows (see the table).")
    if spec.filters.describe():
        lines.append("")
        lines.append(f"Filters: {spec.filters.describe()}.")
    if unit == "percent" and spec.mode not in ("comparison",):
        pass
    lines.append("")
    lines.append(f"_{DEFINITIONS.get(spec.metric, '')}_")
    return "\n".join(lines).strip()


def _outcome(
    *, title: str, metric: str, metric_label: str, unit: str, period: Period, comparison: Period | None,
    mode: str, sql: str, qr: Any, chart: dict[str, Any] | None, answer: str, notes: list[str], method: str,
    group: str | None = None,
) -> dict[str, Any]:
    rows = qr.rows
    if group in off.TIME_DIMS and rows:
        # The chart and answer already format time labels; normalise the exposed rows too
        # (e.g. "2025-07-01T00:00:00+00:00" -> "Jul 2025") so tables/JSON are human-readable.
        rows = [{**r, "label": _format_label(group, r.get("label"))} for r in rows]
    return {
        "title": title,
        "metric": metric,
        "metric_label": metric_label,
        "unit": unit,
        "period": _period_dict(period),
        "comparison": _period_dict(comparison),
        "mode": mode,
        "group": group,
        "method": method,
        "sql": sql,
        "columns": qr.columns,
        "rows": rows,
        "row_count": qr.row_count,
        "truncated": qr.truncated,
        "duration_ms": qr.duration_ms,
        "guard": qr.guard,
        "chart": chart,
        "answer": answer,
        "notes": notes,
    }


def _run_offline(question: str) -> dict[str, Any] | None:
    spec = off.build_query_spec(question, default_period=latest_month())
    if spec is None:
        return None
    try:
        qr = execute_sql(spec.sql)
    except (GuardError, QueryExecutionError):
        return None
    if spec.mode == "comparison":
        err = _comparison_shape_error(qr.rows, qr.columns, grouped=spec.group is not None)
        if err:
            return None
    chart, scalar = _offline_chart(spec, qr.rows)
    answer = _answer_markdown(spec, qr.rows, scalar, chart)
    return _outcome(
        title=spec.title, metric=spec.metric, metric_label=spec.metric_label, unit=spec.unit,
        period=spec.period, comparison=spec.comparison, mode=spec.mode, sql=spec.sql, qr=qr,
        chart=chart, answer=answer, notes=list(spec.notes) + [DEFINITIONS.get(spec.metric, "")], method="offline",
        group=spec.group,
    )


def _looks_numeric(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

# Column aliases that LLM-written SQL commonly produces, rendered in Persian for Persian answers.
_COLUMN_LABELS_FA: dict[str, str] = {
    "value": "مقدار",
    "label": "برچسب",
    "name": "نام",
    "month": "ماه",
    "category": "دسته",
    "product": "محصول",
    "brand": "برند",
    "region": "منطقه",
    "segment": "بخش مشتری",
    "device": "دستگاه",
    "channel": "کانال",
    "source": "منبع",
    "count": "تعداد",
    "orders": "سفارش‌ها",
    "order_count": "تعداد سفارش",
    "completed_orders": "سفارش‌های تکمیل‌شده",
    "customers": "مشتریان",
    "active_customers": "مشتریان فعال",
    "units": "تعداد فروش",
    "units_sold": "تعداد فروش",
    "sessions": "نشست‌ها",
    "refunds": "بازپرداخت",
    "refund_rate": "نرخ بازپرداخت",
    "cancellation_rate": "نرخ لغو",
    "conversion_rate": "نرخ تبدیل",
    "checkout_completion": "نرخ تکمیل پرداخت",
    "payment_failure_rate": "نرخ خطای پرداخت",
    "net_revenue": "درآمد خالص",
    "gross_revenue": "درآمد ناخالص",
    "gross_profit": "سود ناخالص",
    "aov": "میانگین ارزش سفارش",
    "previous_value": "مقدار دوره قبل",
    "prev_value": "مقدار دوره قبل",
    "previous": "دوره قبل",
    "prev": "دوره قبل",
    "change_value": "تغییر",
    "delta": "تغییر",
    "delta_pct": "درصد تغییر",
    "change_pct": "درصد تغییر",
    "pct_change": "درصد تغییر",
    "share": "سهم",
    "share_pct": "سهم",
    "rate": "نرخ",
}

_ROW_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "no_rows": "no rows returned.",
        "rows": "{n} row(s) returned:",
        "more": "…and {n} more rows (see the table).",
    },
    "fa": {
        "no_rows": "ردیفی برنگشت.",
        "rows": "{n} ردیف برگشت:",
        "more": "…و {n} ردیف دیگر (جدول را ببین).",
    },
}


def _humanize_column(name: str, lang: str = "en") -> str:
    raw = str(name).replace("_", " ").strip()
    if lang == "fa":
        return _COLUMN_LABELS_FA.get(str(name).strip().lower().replace(" ", "_"), raw)
    return raw.capitalize()


def _comparison_shape_error(
    rows: list[dict[str, Any]], columns: list[str], grouped: bool
) -> str | None:
    """Validate the one-row (or one-row-per-group) comparison result contract."""
    lowered = {str(c).lower() for c in columns}
    missing = [c for c in off.COMPARISON_COLUMNS if c not in lowered]
    problems: list[str] = []
    if missing:
        problems.append(
            "Comparison queries must return the columns "
            + ", ".join(off.COMPARISON_COLUMNS)
            + f"; missing: {', '.join(missing)}."
        )
    if grouped:
        if not rows:
            problems.append("The grouped comparison returned no rows.")
        if "label" not in lowered:
            problems.append(
                "Grouped comparison queries must include a label column next to "
                + ", ".join(off.COMPARISON_COLUMNS)
                + "."
            )
    elif len(rows) != 1:
        problems.append(
            f"The question asks for a comparison, but the query returned {len(rows)} rows. "
            "Return exactly ONE row with value, previous_value, change_value and delta_pct "
            "(two CTEs combined with CROSS JOIN); do not return one row per period."
        )
    for row in rows:
        row_cols = {str(k).lower() for k in row}
        missing_row = [c for c in off.COMPARISON_COLUMNS if c not in row_cols]
        if missing_row:
            problems.append("Comparison row is missing columns: " + ", ".join(missing_row) + ".")
            break
    return " ".join(problems) if problems else None


def _render_rows_answer(
    title: str, unit: str, columns: list[str], rows: list[dict[str, Any]], scalar: Any, lang: str = "en"
) -> str:
    """Deterministic markdown answer built only from the executed query's rows.

    Used for LLM-written SQL: the model produced the query without seeing the result,
    so its own summary cannot be trusted — every figure here comes from the rows.
    ``lang`` ("en" or "fa") localises the wrapper text and the column labels.
    """
    fa = lang == "fa"
    text = _ROW_TEXT["fa" if fa else "en"]

    def fmt(u: str, v: Any) -> str:
        out = fmt_value(u, v)
        return "—" if fa and out == "n/a" else out

    def fmt_col(col: str, v: Any) -> str:
        if v is None:
            return "—" if fa else "n/a"
        if str(col).lower() in ("delta_pct", "change_pct", "pct_change"):
            return format_signed_percent(v)
        return fmt(unit, v)

    def count(n: int) -> str:
        return str(n).translate(_FA_DIGITS) if fa else str(n)

    if scalar is not None and len(columns) == 1:
        return f"**{title}: {fmt(unit, scalar)}**"
    if not rows:
        return f"**{title}** — {text['no_rows']}"
    lines: list[str] = [f"**{title}** — {text['rows'].format(n=count(len(rows)))}"]
    if len(rows) == 1:
        lines.append("")
        for col in columns:
            v = rows[0].get(col)
            if _looks_numeric(v):
                lines.append(f"- **{_humanize_column(col, lang)}:** {fmt_col(col, v)}")
        return "\n".join(lines)
    label_col = next((c for c in columns if not all(_looks_numeric(r.get(c)) for r in rows)), None)
    value_cols = [c for c in columns if c != label_col and any(_looks_numeric(r.get(c)) for r in rows)][:2]
    lines.append("")
    is_comparison = all(any(str(c).lower() == need for c in columns) for need in off.COMPARISON_COLUMNS)
    for r in rows[:8]:
        if is_comparison and label_col:
            lines.append(
                f"- **{r.get(label_col)}:** Value: {fmt_col('value', r.get('value'))}, "
                f"Previous: {fmt_col('previous_value', r.get('previous_value'))}, "
                f"Change: {fmt_col('change_value', r.get('change_value'))}, "
                f"Change %: {fmt_col('delta_pct', r.get('delta_pct'))}"
            )
        elif label_col and value_cols:
            vals = ", ".join(f"{_humanize_column(c, lang)}: {fmt_col(c, r.get(c))}" for c in value_cols)
            lines.append(f"- **{r.get(label_col)}:** {vals}")
        else:
            lines.append("- " + ", ".join(f"{_humanize_column(c, lang)}: {r.get(c)}" for c in columns[:4]))
    if len(rows) > 8:
        lines.append(f"- {text['more'].format(n=count(len(rows) - 8))}")
    return "\n".join(lines)


def _chart_from_rows(rows: list[dict[str, Any]], columns: list[str], title: str, chart_type: str, unit: str) -> tuple[dict[str, Any] | None, Any]:
    if not rows:
        return None, None
    if len(rows) == 1 and len(rows[0]) == 1:
        return None, rows[0][columns[0]]
    label_col = next((c for c in columns if not all(_looks_numeric(r.get(c)) for r in rows if r.get(c) is not None)), columns[0])
    value_cols = [c for c in columns if c != label_col and any(_looks_numeric(r.get(c)) for r in rows)]
    if not value_cols:
        return None, None
    if "value" in value_cols:
        value_cols = ["value"]
    else:
        value_cols = value_cols[:2]
    data = [{**{label_col: r.get(label_col)}, **{c: r.get(c) for c in value_cols}} for r in rows][:60]
    is_time = chart_type == "line"
    ctype = "line" if is_time else ("bar" if len(value_cols) == 1 else "comparison")
    if ctype == "comparison" and len(value_cols) >= 2:
        default_labels = [c.replace("_", " ").title() for c in value_cols[:2]]
        return _chart("analytics_main", title, "bar", unit, data, [{"key": value_cols[0], "label": default_labels[0]}, {"key": value_cols[1], "label": default_labels[1]}], x_key=label_col), None
    return _chart("analytics_main", title, ctype, unit, data, [{"key": value_cols[0], "label": value_cols[0].replace("_", " ").title()}], x_key=label_col), None


def _asks_single_ranking(question: str) -> bool:
    """True when the question asks for a single top/bottom item (e.g. "which category ... most")."""
    spec = off.build_query_spec(question, default_period=latest_month())
    return bool(spec and spec.mode == "ranking" and spec.limit == 1)


def _run_llm(question: str, usage: UsageTracker) -> dict[str, Any] | None:
    error: str | None = None
    lang = detect_language(question)
    single_ranking = _asks_single_ranking(question)
    for _attempt in range(2):
        data = llm_json(SQL_SYSTEM, render_sql_user(question, error, lang), usage, max_output_tokens=900)
        sql = str(data.get("sql") or "").strip()
        if not sql:
            error = "No SQL was returned."
            continue
        try:
            validate_sql(sql)
            qr = execute_sql(sql)
        except GuardError as exc:
            error = f"SQL guard rejected the query [{exc.code}]: {exc.message}"
            continue
        except QueryExecutionError as exc:
            error = f"Database error [{exc.code}]: {exc.message}"
            continue
        if single_ranking and len(qr.rows) != 1:
            error = (
                f"The question asks for the single top/highest result, but the query returned "
                f"{len(qr.rows)} rows. Return exactly ONE row using ORDER BY ... DESC LIMIT 1."
            )
            continue
        if off.is_comparison_question(question):
            shape_error = _comparison_shape_error(
                qr.rows, qr.columns, grouped=off.is_grouped_comparison_question(question)
            )
            if shape_error:
                error = shape_error
                continue
        unit = str(data.get("unit") or "number").lower()
        if unit not in ("currency", "percent", "number"):
            unit = "number"
        title = str(data.get("title") or "Query result")[:120]
        chart_type = str(data.get("chart_type") or "bar").lower()
        chart, scalar = _chart_from_rows(qr.rows, qr.columns, title, chart_type, unit)
        period = latest_month()
        # The model wrote the SQL without seeing the rows, so its own "summary" cannot be
        # trusted (it tends to invent figures). Render the answer from the executed rows;
        # the verifier treats it as deterministic because every figure comes from the result.
        summary = _render_rows_answer(title, unit, qr.columns, qr.rows, scalar, lang)
        return {
            "title": title, "metric": "llm", "metric_label": title, "unit": unit,
            "period": _period_dict(period), "comparison": None, "mode": "llm", "group": None,
            "method": "llm", "sql": sql, "columns": qr.columns, "rows": qr.rows, "row_count": qr.row_count,
            "truncated": qr.truncated, "duration_ms": qr.duration_ms, "guard": qr.guard, "chart": chart,
            "answer": summary, "notes": ["SQL generated by the configured LLM; validated by the static guard and executed on the read-only role."],
            "summary_from_llm": False, "scalar": scalar,
        }
    return None


NO_MATCH_ANSWER = (
    "Sorry, I didn't understand this question — I could not map it to one of the supported metrics. "
    "I can answer questions about **net / gross revenue, gross profit, refunds and refund rate, AOV, "
    "completed orders, active customers, units sold, sessions, conversion rate, checkout completion, "
    "cancellation rate, payment failure rate, support tickets** — for a month, quarter, year or the "
    "last N days, optionally grouped or filtered by category, product, brand, region, customer segment, "
    "device, channel or traffic source."
)

NO_MATCH_ANSWER_FA = (
    "متأسفم، این پرسش را متوجه نشدم — نتوانستم آن را به یکی از معیارهای پشتیبانی‌شده نگاشت کنم. "
    "می‌توانم دربارهٔ **درآمد خالص/ناخالص، سود ناخالص، بازپرداخت‌ها و نرخ بازپرداخت، میانگین ارزش سفارش، "
    "سفارش‌های تکمیل‌شده، مشتریان فعال، تعداد فروش، نشست‌ها، نرخ تبدیل، نرخ تکمیل پرداخت، نرخ لغو، "
    "نرخ خطای پرداخت و تیکت‌های پشتیبانی** پاسخ دهم — برای یک ماه، فصل، سال یا N روز گذشته، "
    "به‌صورت اختیاری به تفکیک یا با فیلتر دسته، محصول، برند، منطقه، بخش مشتری، دستگاه، کانال یا منبع ترافیک."
)


def _no_match_outcome(question: str) -> dict[str, Any]:
    fa = detect_language(question) == "fa"
    return {
        "title": "پرسش تحلیلی پشتیبانی‌نشده" if fa else "Unsupported analytics question",
        "metric": "none", "metric_label": "n/a", "unit": "number",
        "period": _period_dict(latest_month()), "comparison": None, "mode": "unmatched", "group": None,
        "method": "offline", "sql": "", "columns": [], "rows": [], "row_count": 0, "truncated": False,
        "duration_ms": 0.0, "guard": {}, "chart": None,
        "answer": NO_MATCH_ANSWER_FA if fa else NO_MATCH_ANSWER, "notes": [],
    }


def run_analytics(question: str, usage: UsageTracker | None = None) -> dict[str, Any]:
    """Answer a simple analytics question. Returns an outcome dict (see module docstring)."""
    if settings.llm_enabled and usage is not None:
        try:
            llm_outcome = _run_llm(question, usage)
            if llm_outcome is not None:
                return llm_outcome
        except (LLMError, Exception):
            pass
    offline = _run_offline(question)
    if offline is not None:
        return offline
    if settings.llm_enabled and usage is not None:
        # LLM was enabled but failed before producing a usable query: surface a clean error outcome
        pass
    return _no_match_outcome(question)
