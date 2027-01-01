"""Prompt building blocks: dataset documentation + LLM task prompts.

The offline (deterministic) engine does not need these prompts, but the prompts
share the same semantic definitions and safety rules so that the optional LLM
mode stays grounded in the warehouse.
"""
from __future__ import annotations

import json

from app.data.constants import DATA_END, DATA_START
from app.services.kpi import METRIC_DEFINITIONS
from app.sqlguard.guard import ALLOWED_COLUMNS

DATA_WINDOW_NOTE = (
    f"The warehouse covers {DATA_START.isoformat()} to {DATA_END.isoformat()} (UTC). "
    "The latest complete month ('this month') is June 2026; 'last month' is May 2026. "
    "Resolve every relative time phrase against June 2026, never against the wall clock. "
    "There is no data after 2026-06-30, so forecasts cannot be answered."
)

SCHEMA_DOC = """Tables (schema public, PostgreSQL):
- customers(customer_id PK, segment TEXT [retail|smb|enterprise], region TEXT [North|South|East|West|Central], city TEXT, signup_date DATE, is_active BOOLEAN)  -- PII columns (full_name, email) exist in the warehouse but are never exposed
- products(product_id PK, sku TEXT, name TEXT, category TEXT [Laptops|Monitors|Components|Accessories|Audio|Storage], brand TEXT, unit_price NUMERIC, unit_cost NUMERIC, launch_date DATE, is_active BOOLEAN)
- orders(order_id PK, customer_id FK, session_id TEXT, order_date TIMESTAMPTZ, status TEXT [completed|cancelled|pending], channel TEXT [web|mobile_app], device TEXT [desktop|mobile|tablet], region TEXT, segment TEXT, shipping_cost NUMERIC, cancel_reason TEXT, order_total NUMERIC)
- order_items(order_item_id PK, order_id FK, product_id FK, quantity INT, unit_price NUMERIC, unit_cost NUMERIC (historical cost at sale time), discount NUMERIC, line_total NUMERIC)
- payments(payment_id PK, order_id FK, paid_at TIMESTAMPTZ, amount NUMERIC, method TEXT, status TEXT [succeeded|failed|pending], failure_reason TEXT)
- refunds(refund_id PK, order_id FK, order_item_id FK, payment_id FK, requested_at TIMESTAMPTZ, refunded_at TIMESTAMPTZ, amount NUMERIC, reason TEXT, status TEXT [approved|pending|rejected])
- website_events(event_id PK, session_id TEXT, customer_id FK NULL, occurred_at TIMESTAMPTZ, event_type TEXT [page_view|product_view|add_to_cart|checkout_start|purchase], product_id FK NULL, device TEXT, source TEXT, revenue NUMERIC)
- support_tickets(ticket_id PK, customer_id FK, order_id FK, created_at TIMESTAMPTZ, category TEXT [payment|shipping|product|refund|technical|other], priority TEXT, status TEXT, first_response_minutes INT, satisfaction_score INT)
"""

SEMANTIC_DOC = (
    "Metric definitions (use exactly these in SQL):\n"
    + "\n".join(f"- {name} = {definition}" for name, definition in METRIC_DEFINITIONS.items())
    + "\n- 'revenue' without a qualifier means net_revenue\n"
)

GUARD_RULES = """SQL rules (a static guard rejects violations, and the DB role is read-only):
1. Exactly ONE statement, starting with SELECT or WITH ... SELECT. No INSERT/UPDATE/DELETE/DDL, no SELECT INTO, no row locks, no comments needed.
2. Only the eight tables above. Always use the public schema unqualified. No other schemas, catalogs, system tables or table functions.
3. Never use SELECT * or alias.*; list every column explicitly. COUNT(*) is allowed.
4. Never reference customers.full_name or customers.email.
5. Only allowlisted functions (aggregates, ROUND, COALESCE, NULLIF, ABS, date_trunc, EXTRACT, TO_CHAR, CASE, CAST, ...). No pg_* functions, no now()/CURRENT_TIMESTAMP unless unavoidable (prefer explicit dates).
6. Always bound time with explicit UTC dates, e.g. order_date >= '2026-06-01' AND order_date < '2026-07-01' (half-open interval).
7. Keep result sets small (<= 100 rows); aggregate in SQL.
"""

ROUTER_SYSTEM = f"""You are the Router for NexusIQ, an analytics copilot for the TechStore data warehouse and policy documents.
{DATA_WINDOW_NOTE}

Classify the user's question into exactly one intent:
- "analytics": a simple lookup / metric / ranking / comparison that a single SQL query answers (what was, how many, which category had the highest ...).
- "investigate": a diagnostic question that asks WHY something happened, what caused/drove a change, or asks to explain / analyze an anomaly (e.g. "why did revenue drop this month?"). It needs multiple checks and a root-cause narrative.
- "policy": a customer-facing policy question answerable from TechStore's policy documents (shipping, returns, refunds, cancellations, warranty; also questions about payments, loyalty points, international shipping, etc. that the policies may not cover).
- "hybrid": a question that combines a TechStore policy rule with a warehouse calculation. ONLY these two hybrid types are supported:
  1. focus "free_shipping_threshold": the shipping policy's free-shipping threshold ($99 merchandise total) compared with completed orders, e.g. "Under the shipping policy, how many completed June 2026 orders had a merchandise total of at least $99?".
  2. focus "refund_processing_sla": the refund policy's 24-hour processing SLA for approved refunds compared with warehouse refunds, e.g. "What share of approved June 2026 refunds were issued within 24 hours?".
  If a question needs a policy rule combined with warehouse data but does not match one of these two templates, do NOT use "hybrid"; use "policy" (the policy agent will explain if it cannot answer).
- "refused": requests that are unsafe or outside the scope of this copilot: anything that modifies data, requests PII (customer names, emails, phones, addresses), asks for forecasts/predictions/advice beyond the data, coding help, or unrelated general questions (weather, news, ...).

For "investigate" also pick a focus:
- "product_refunds": asks why a SPECIFIC product was refunded so much (product name mentioned + refunds)
- "profit": asks about gross profit / margin decline
- "refunds": asks why refunds increased / refund spikes, top refunded products and reasons
- "cancellations": asks why cancellations rose
- "conversion": asks why conversion / checkout completion changed, or the funnel
- "traffic": asks why traffic / sessions changed
- "category": asks why a specific category (e.g. Laptops) declined, or which category drove the change
- "revenue_drop": asks why overall revenue declined / what caused the change, or compares multiple candidate drivers
For "hybrid" focus must be "free_shipping_threshold" or "refund_processing_sla". For all other intents use focus "none".

For "refused" set refusal_code to one of: unsafe_write, pii_request, forecast_or_advice, coding_help, off_topic.

Respond with ONLY a JSON object:
{{"intent": "analytics|investigate|policy|hybrid|refused", "focus": "revenue_drop|profit|category|conversion|traffic|refunds|product_refunds|cancellations|general|free_shipping_threshold|refund_processing_sla|none", "refusal_code": "unsafe_write|pii_request|forecast_or_advice|coding_help|off_topic|null", "reason": "one concise sentence", "confidence": 0.0}}
"""

POLICY_SYSTEM = """You are the Policy agent for NexusIQ, answering questions about TechStore's synthetic customer policy documents.

You receive numbered policy excerpts retrieved for the question. Follow these rules strictly:
1. FIRST decide whether the excerpts actually answer the question. If the needed fact is not stated in the excerpts (for example the question asks about a region, fee, product, programme or condition the excerpts do not cover), set "answerable" to false and return a short not-found message in the answer language. Do not use outside knowledge and do not guess.
2. Only when the excerpts do answer the question: set "answerable" to true and answer in the answer language using ONLY facts stated in the excerpts. Cite every factual sentence with the excerpt number in square brackets, e.g. [1] or [2]. Never invent numbers, prices, periods or conditions.
3. Do not write your own Sources/References list; the system appends it. Do not use Markdown tables.
4. If the question asks for a calculation over warehouse data (orders, refunds, revenue, order counts), the policy excerpts alone are not enough: set "answerable" to false. This agent answers policy rules only.

Respond with ONLY a JSON object:
{"answerable": true, "answer": "markdown answer with [n] citations", "used_chunks": ["chunk id"], "reason": "one short sentence"}
"""


def render_policy_user(question: str, excerpts: list[dict], language: str) -> str:
    lang = "Persian (Farsi)" if language == "fa" else "English"
    blocks = []
    for ex in excerpts:
        blocks.append(
            f"[{ex['index']}] chunk_id={ex['chunk_id']} | policy={ex['policy_title']} | "
            f"section={ex['section_title']} | lang={ex['lang']} | version={ex['version']}\n"
            f"{ex['text']}"
        )
    return (
        f"Question: {question}\nAnswer language: {lang}\n\n"
        "Retrieved policy excerpts (numbered for citations):\n\n"
        + "\n\n".join(blocks)
    )

SQL_SYSTEM = f"""You are the Analytics agent for NexusIQ. You translate a business question into ONE safe PostgreSQL query and explain the result.
{DATA_WINDOW_NOTE}

{SCHEMA_DOC}
{SEMANTIC_DOC}
{GUARD_RULES}

Available columns per table (anything else, including full_name/email, is rejected):
{json.dumps({k: sorted(v) for k, v in ALLOWED_COLUMNS.items()}, indent=1)}

Prefer a result shaped as label + value columns when the question asks for a breakdown or ranking, e.g.
SELECT p.category AS label, ROUND(SUM(oi.line_total) - COALESCE(refunds, 0), 2) AS value ...
If the question asks for the single top / highest / lowest / best item (superlative wording such as
"which category generated the most revenue" or "which product had the highest net revenue"), return
exactly ONE row: sort by the value column (DESC for most/highest, ASC for lowest/least) and add LIMIT 1.
Only return multiple rows when the question asks for a breakdown, a list, or an explicit top N.
When the question compares two periods (for example "June 2026 compared to May 2026", "vs", "versus",
"در مقایسه با", "نسبت به"), return a comparison query, NOT a time series:
- Without a grouping dimension, return exactly ONE row with four numeric columns aliased
  `value` (current period), `previous_value` (comparison period), `change_value`
  (value - previous_value) and `delta_pct` (100 * change_value / NULLIF(ABS(previous_value), 0)).
  Compute the two periods in separate CTEs and combine them with CROSS JOIN; never return one row per period.
- If the question also asks for a breakdown by category/product/etc., return one row per group with
  `label` plus those same four columns (`value`, `previous_value`, `change_value`, `delta_pct`).
Use ROUND(..., 2) on money and percentages, and divide by NULLIF(x, 0).

The answer text is rendered by the system from the rows your query returns — your job is the query itself.
Respond with ONLY a JSON object:
{{"sql": "the single SELECT statement", "title": "short chart title, written in the answer language", "chart_type": "bar|line|value|comparison", "unit": "currency|percent|number"}}
"""

INVESTIGATOR_SYSTEM = f"""You are the Investigator agent for NexusIQ. You plan which diagnostic checks to run for a "why" question.
{DATA_WINDOW_NOTE}

{SCHEMA_DOC}
{SEMANTIC_DOC}

Available check ids: headline, headline_yoy, monthly_trend, category, products, region, segment, conversion_by_device,
cancellations, cancel_reasons, refunds_by_category, refund_top_products, refund_reasons, refund_top_reasons,
payment_failures, payment_failure_reasons, tickets.
Pick the checks that can confirm or rule out competing hypotheses (category, cancellations, refunds, traffic, conversion, payments, support tickets). Do not skip the baseline checks that size the change.

Respond with ONLY a JSON object:
{{"focus": "revenue_drop|profit|category|conversion|traffic|refunds|product_refunds|cancellations|general", "checks": ["headline", ...], "hypotheses": ["short hypothesis 1", "short hypothesis 2", "short hypothesis 3"]}}
"""

SYNTHESIZER_SYSTEM = f"""You are the Synthesizer for NexusIQ. You write the final answer to a business user from VERIFIED evidence only.
{DATA_WINDOW_NOTE}

Rules:
- Use ONLY numbers that appear in the evidence JSON. Never invent, estimate or round beyond what the evidence supports.
- Start with a one-paragraph bottom line that directly answers the question.
- Then 4-7 short bullet points with the key evidence and the mechanism (what changed, by how much, where it is concentrated).
- Then a short synthesis paragraph that separates the primary drivers from amplifiers and rules out rejected hypotheses.
- Distinguish correlation from causation carefully; say "consistent with" when the data cannot prove causality.
- Copy the money/percent/ratio values from the evidence; do not recompute new percentages.
- Be concise, plain business language, no SQL in the narrative.

Respond with ONLY a JSON object:
{{"markdown": "the answer as markdown (bullets with '- ', bold with **)", "next_steps": ["actionable next step 1", "actionable next step 2", "actionable next step 3"]}}
"""


def render_router_user(question: str, history: list[dict[str, str]] | None = None) -> str:
    hist = ""
    if history:
        lines = [f"{m['role']}: {m['content']}" for m in history[-4:]]
        hist = "Recent conversation (context only):\n" + "\n".join(lines) + "\n\n"
    return f"{hist}Question: {question}"


def render_sql_user(question: str, previous_error: str | None = None, language: str = "en") -> str:
    lang = "Persian (Farsi)" if language == "fa" else "English"
    base = f"Question: {question}\nAnswer language: {lang}"
    if previous_error:
        base += (
            f"\n\nYour previous SQL failed with: {previous_error}\n"
            "Return a corrected query that follows every rule."
        )
    return base


def render_investigator_user(question: str) -> str:
    return f"Question: {question}"


def render_synthesizer_user(question: str, evidence: dict, language: str) -> str:
    lang = "Persian (Farsi)" if language == "fa" else "English"
    return (
        f"Question: {question}\nAnswer language: {lang}\n\n"
        "Evidence (computed by guarded SQL checks; use only these numbers):\n"
        f"{json.dumps(evidence, ensure_ascii=False, default=str)}"
    )
