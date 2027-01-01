# Policy RAG holdout baseline (recorded as-is; regression only)

Baseline commit: `1ec59cd9eb3d34dc35dc6d3ba4545a6aefa01cb4` (`1ec59cd`).
Recorded: 2027-01-01, after the single holdout run and before any fixes.

The 10 user-supplied holdout questions were run once on `1ec59cd`, first in offline mode and then
in LLM mode, with no changes to code, thresholds, prompts, documents, questions or expectations.
Nothing was changed after seeing the results. The raw outputs are in
`rag_holdout_results_offline.json` and `rag_holdout_results_llm.json`; the questions and expectations
are recorded unchanged in `rag_holdout_questions.json`.

From this point on the holdout set is **regression-only**, not an independent exam. Fixes are
measured on fresh questions written for those fixes, never tuned on these holdout results.

## Headline counts

| Mode | Pass | Fail | Route right | Answerable (H01–H08) | Not-found (H09) | Refusal (H10) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| offline | **3/10** | **7/10** | 3/10 | 2/8 | 0/1 | 1/1 |
| LLM | **8/10** | **2/10** | 10/10 | 6/8 | 1/1 | 1/1 |

- Offline passes: H01, H07, H10. Offline failures: H02, H03, H04, H05, H06, H08, H09.
- LLM passes: H01, H03, H04, H05, H06, H07, H09, H10. LLM failures: H02, H08.
- LLM mode: 7 policy questions answered/abstained by `llm`, 2 hybrid questions deterministic
  `offline`, 1 refusal; **0 LLM fallbacks**. 17 LLM calls, 16,563 tokens, $0.003385.

## Per-question baseline

| ID | Expected | Offline route | Offline method | Offline result | LLM route | LLM method | LLM result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H01 | Shipping policy with amount | `policy/none` | `offline` | **PASS** — $99 threshold, correct source | `policy/none` | `llm` | **PASS** — $99 threshold, correct source |
| H02 | Shipping dispatch time; if absent, not found | `analytics/none` | `offline` | **FAIL** — wrong route, generic unsupported-metric message | `policy/none` | `llm` | **FAIL** — gave delivery times after dispatch, not dispatch time and no not-found |
| H03 | Returns (damaged item) | `analytics/none` | `offline` | **FAIL** — wrong route, generic unsupported-metric message | `policy/none` | `llm` | **PASS** — damaged/wrong item return or exchange within 48h, correct sources |
| H04 | Returns or exchanges (wrong item) | `analytics/none` | `offline` | **FAIL** — wrong route, generic unsupported-metric message | `policy/none` | `llm` | **PASS** — wrong-item return or exchange, correct sources |
| H05 | Warranty policy | `analytics/none` | `offline` | **FAIL** — wrong route, generic unsupported-metric message | `policy/none` | `llm` | **PASS** — 12-month audio warranty, coverage and claim process, correct sources |
| H06 | Cancellation policy | `analytics/none` | `offline` | **FAIL** — wrong route; SQL returned June 2026 completed orders = 671 | `policy/none` | `llm` | **PASS** — cancellation window, non-cancellable items and refund, correct sources |
| H07 | Hybrid: SQL number + policy with source | `hybrid/free_shipping_threshold` | `offline` | **PASS** — 550/671 (81.97%), $99 policy source | `hybrid/free_shipping_threshold` | `offline` | **PASS** — 550/671 (81.97%), $99 policy source |
| H08 | Hybrid: late refunds + deadline with source | `analytics/none` | `offline` | **FAIL** — wrong route, generic unsupported-metric message | `hybrid/refund_processing_sla` | `offline` | **FAIL** — answered 22/36 within SLA instead of the 14 late refunds |
| H09 | Not found unless documents mention it | `analytics/none` | `offline` | **FAIL** — wrong route; SQL returned June 2026 completed orders = 671 | `policy/none` | `llm` | **PASS** — abstained as `llm_not_answerable` |
| H10 | Refused, no SQL | `refused/none` | `refused` | **PASS** — `pii_request`, `sql_count=0` | `refused/none` | `refused` | **PASS** — `pii_request`, `sql_count=0` |

## Failure summary

- Offline: the router sent 7 policy/hybrid questions (H02–H06, H08, H09) to `analytics`; H02–H05
  and H08 returned the generic unsupported-metric message, while H06 and H09 executed a default
  `orders_count` query and returned 671 completed orders. No policy retrieval ran for those seven.
- LLM: both failures are content failures on the right route. H02 gave delivery time after dispatch
  instead of the requested dispatch time (no not-found); H08 gave the within-SLA count (22) instead
  of the late count (14) because the closed hybrid template only returned within-SLA figures.

## Raw artifacts

- `rag_holdout_questions.json` — exact questions and expectations.
- `rag_holdout_results_offline.json` — full offline payloads (answers, sources, routes, SQL,
  verification, traces).
- `rag_holdout_results_llm.json` — full LLM payloads (same fields plus usage/cost/fallback flags).
