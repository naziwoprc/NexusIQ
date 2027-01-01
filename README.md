# NexusIQ

[![CI](https://github.com/naziwoprc/NexusIQ/actions/workflows/ci.yml/badge.svg)](https://github.com/naziwoprc/NexusIQ/actions/workflows/ci.yml)

**An AI analytics copilot for an online store's data warehouse.** The sales manager sees that revenue
dropped, asks *"Why did revenue drop this month?"* in plain language, and gets back a grounded answer:
the numbers, the charts, the SQL that produced them, the hypotheses that were ruled out, and the next
steps to check.

The demo warehouse is a fictional store, **TechStore** (laptops and accessories), with 2 years of
synthetic data and a deliberately planted June 2026 incident (laptop revenue collapse caused by
out-of-stock cancellations, quality refunds, and a mobile checkout leak). Because the root cause is
known, the system's answers can be scored against it.

> **Status:** complete and verified end to end. `244` backend tests passing and `1` skipped by default
> (`245` passing in the separate RAG CI job with the real local E5 model), `30/30` evaluation questions
> passing in offline mode, and the recorded LLM run reaching SQL correctness **24/24 (100.0%)** and
> answer correctness **30/30 (100.0%)**, with **1 offline fallback (`S12`)** (PostgreSQL + FastAPI +
> Next.js stack starts with `docker compose up`). The policy/hybrid RAG feature is covered separately
> below.

---

## Screenshots

Captured from the running stack (`docker compose up`, optional LLM mode on NanoGPT).

| Overview — dark, FA | Overview — light, EN |
| --- | --- |
| ![Overview, dark theme, Persian](docs/screenshots/overview-dark-fa.png) | ![Overview, light theme, English](docs/screenshots/overview-light-en.png) |

**Copilot — “Why did revenue drop this month?”** (Persian, dark): the answer, the live Run inspector
(17 SQL queries · 17/17 checks · tokens · cost), the charts, the key evidence, the tested hypotheses
(supported / partial / ruled out) and the SQL ledger in the Trace page.

| Copilot — answer + run inspector | Copilot — charts |
| --- | --- |
| ![Copilot answer](docs/screenshots/copilot-dark-fa.png) | ![Copilot charts](docs/screenshots/copilot-charts-dark-fa.png) |

| Key evidence | Hypotheses |
| --- | --- |
| ![Key evidence](docs/screenshots/copilot-findings-dark-fa.png) | ![Hypotheses](docs/screenshots/copilot-hypotheses-dark-fa.png) |

| Copilot — light, EN (simple question, one guarded query) | Trace — run summary, number-source check, timeline |
| --- | --- |
| ![Copilot light English](docs/screenshots/copilot-light-en.png) | ![Trace](docs/screenshots/trace-dark-fa.png) |

| Trace — step timeline | Trace — SQL ledger (expanded) |
| --- | --- |
| ![Trace timeline](docs/screenshots/trace-timeline-dark-fa.png) | ![Trace SQL ledger](docs/screenshots/trace-sql-dark-fa.png) |

| Mobile — Overview | Mobile — Copilot | Mobile — navigation drawer |
| --- | --- | --- |
| ![Mobile overview](docs/screenshots/mobile-overview-dark-fa.png) | ![Mobile copilot](docs/screenshots/mobile-copilot-dark-fa.png) | ![Mobile drawer](docs/screenshots/mobile-drawer-dark-fa.png) |

---

## Architecture

```
Next.js dashboard (Overview · Copilot · Trace) — bilingual FA/EN, light/dark
        │  REST + Server-Sent Events
        ▼
FastAPI  (/api/overview · /api/copilot/ask · /api/copilot/ask/stream · /api/trace/runs)
        │
        ▼
LangGraph orchestration
  route ──► refuse ────────────────────────────────────┐
        ├─► analytics ─────────────────────────────────┤
        ├─► investigate ─► synthesize ─────────────────┤
        └─► retrieve ─┬─► policy_answer ───────────────┤
                      └─► hybrid_plan ─► hybrid_answer ┤
                                                       ▼
                                                  verify ─► finalize (persist trace)
        │
        ▼
Controlled SQL tool:  validate_sql (AST guard)  →  execute_sql (read-only role,
                      read-only transaction, 3 s timeout, row limit)
        │
        ▼
PostgreSQL 16   (8 warehouse tables + copilot_runs bookkeeping table)
```

Agents never touch the database directly. Every query — LLM-written or deterministic — goes through
the static guard and the read-only connection.

## Quick start (Docker Compose)

Requirements: Docker Desktop (Compose v2).

```bash
cp .env.example .env          # development defaults, safe to edit
docker compose up --build -d  # builds the API, starts Postgres 16, seeds on first start
```

On the **first** start the backend container generates and loads the synthetic warehouse (~40–90 s;
`docker compose logs -f backend` shows progress). When it is healthy:

- **Dashboard:** <http://localhost:3000> — Overview, Copilot and Trace pages
- API docs: <http://localhost:8000/docs>
- Health: <http://localhost:8000/api/health>

Ask the main question:

```bash
curl -s -X POST http://localhost:8000/api/copilot/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"Why did revenue drop this month?"}' | jq '.answer, .metrics'
```

Stream it over SSE:

```bash
curl -N -X POST http://localhost:8000/api/copilot/ask/stream \
  -H "Content-Type: application/json" \
  -d '{"question":"Why did revenue drop this month?"}'
```

Stop / reset:

```bash
docker compose down       # stop containers, keep the seeded volume (restart is instant)
docker compose down -v    # stop and delete the data volume (next start re-seeds)
```

## What the main question returns

`POST /api/copilot/ask` with *"Why did revenue drop this month?"* (or the Persian
«چرا درآمد این ماه افت کرد؟»):

| Part | Result |
| --- | --- |
| Route | `investigate` · focus `revenue_drop` |
| Answer | Bottom line + key evidence + synthesis + next steps, grounded in the query results |
| Numbers | Net revenue fell **32.5%** (−$142,374.51) to **$296,317.30** in June 2026 from $438,691.81 in May |
| Evidence | 18 findings, 10 hypotheses (5 supported, 2 partial, 3 ruled out), 7 charts |
| SQL ledger | 17 guarded SELECTs, every one recorded in the trace |
| Planted scenarios | 7/7 detected (`laptops_category`, `cancellation_increase`, `out_of_stock_cancellations`, `refund_increase`, `novabook_pro_14_quality`, `mobile_checkout_drop`, `payment_friction`) |
| Verifier (source check) | Every figure in the answer is found in the evidence (≈150 numbers, 0 without a source). It checks where the numbers come from, not whether the claims are true |
| Trace | Router → Investigator (17 checks) → Synthesizer → Verifier → Finalize, persisted in `copilot_runs` |

Simple questions take the short path: *"What was net revenue in June 2026?"* runs only the Analytics
agent (one guarded SELECT, no investigation). Off-topic, forecast, PII and write requests are refused
before any SQL is generated.

## The dashboard

Next.js 15 (App Router) + React 19 + Tailwind CSS 4 + Recharts, in `frontend/`.

| Page | What it shows |
| --- | --- |
| **Overview** (`/`) | KPI cards with period-over-period deltas, deterministic weekly anomaly alerts (cancellation, order-week refund and payment-failure rates vs prior weeks, with incomplete refund/partial weeks listed), health signals (conversion, cancellation, refund), revenue trend (net vs gross), category mix with share and change, period totals, quick date ranges and a CTA into the Copilot |
| **Copilot** (`/copilot`) | Chat with streaming answers (SSE), rendered markdown, charts, findings, hypotheses with confidence bars, next steps, a collapsible SQL ledger and source-check status. Policy/hybrid answers also show structured **policy sources** (chunk ID, exact quote, version) and a retrieval summary. A live **Run inspector** panel shows the route, metrics, retrieval, detected patterns, graph steps and SQL as they stream in |
| **Trace** (`/trace`) | Every persisted run in a list; selecting one shows its question, answer, metrics (latency, SQL, tokens, cost, checks), source check, detected patterns, full step timeline and SQL ledger. Policy/hybrid runs also show their retrieval summary and cited policy sources |

- **Bilingual with RTL:** the FA / EN toggle in the top bar switches every UI string and flips the
  document direction (`dir="rtl"` for Persian), including mirrored charts, logical spacing and
  Persian labels for metrics, categories, scenarios and chart titles. Sample questions follow the
  selected language; the Copilot answers in the language of the question. The choice is persisted in
  `localStorage`.
- **Light and dark themes:** a sun/moon toggle switches the palette; the preference is persisted and
  applied before first paint (no flash).
  - Light: `#432B1D` `#354024` `#889063` `#FFE7BD` (cream background, deep green primary, sage accents, brown ink)
  - Dark: `#0A0C09` `#1B1F1A` `#2D3F0E` `#8CB31D` (near-black background, olive surfaces, lime accent)
- **Depth and motion:** CSS-only 3D data-core orb on the Copilot empty state, pointer-tracking 3D
  tilt on the KPI cards, aurora glows behind key panels, animated grid background, and reduced-motion
  fallbacks. No 3D or animation libraries — just CSS transforms.
- **Responsive:** fixed sidebar on desktop, sticky top bar with theme/language toggles. On mobile and
  tablet the sidebar is reachable from a hamburger button in the top bar (slide-in drawer with the
  navigation, hints and API status), a bottom tab bar switches pages, and the Copilot **Run inspector**
  opens as a bottom sheet from a floating button above the composer. Charts and grids reflow to a
  single column.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness + database + mode (`offline` / `llm`) |
| `GET` | `/api/meta` | Data window, latest/previous month, categories, metric definitions, sample questions |
| `GET` | `/api/overview?start=&end=` | KPI cards, weekly anomaly alerts, incomplete weeks (`immature_weeks`), health signals, trend, category mix (defaults to last 90 days) |
| `POST` | `/api/copilot/ask` | Full copilot response as JSON; policy/hybrid routes also return `sources` and `retrieval` |
| `POST` | `/api/copilot/ask/stream` | Same run as Server-Sent Events: `open`, `route`, `trace`, `sql`, `answer`, `done` (or `error`) |
| `GET` | `/api/trace/runs?limit=&offset=` | Recent copilot runs (summary) |
| `GET` | `/api/trace/runs/{run_id}` | Full trace of one run (steps, SQL, timings, tokens, source check, and `sources`/`retrieval` for policy/hybrid runs) |

OpenAPI schema is served at `/docs`.

## Policy RAG (policies + hybrid questions)

NexusIQ also answers questions about the synthetic TechStore policy documents and two closed
"policy + warehouse data" questions. The 30-question analytics evaluation suite is unchanged.

### Corpus and retriever

- **Corpus:** 5 policies (`shipping`, `returns`, `refunds`, `cancellations`, `warranty`) in EN and FA,
  4 sections each — 10 Markdown files, 40 chunks under `backend/app/rag/corpus/`. All documents are
  synthetic (`synthetic: true`).
- **Production retriever:** E5 dense retrieval only — `intfloat/multilingual-e5-small` at revision
  `614241f622f53c4eeff9890bdc4f31cfecc418b3`, CPU, 384 dimensions, top-k 4. E5 prefixes are enforced
  in code (`query: ` on questions, `passage: ` on chunks) in `app/rag/embeddings.py`.
- **No score-only abstention:** retrieval only discards chunks below `MIN_CHUNK_SCORE = 0.70`
  (clearly unrelated). Top-score thresholds were weak at separating near-topic unanswerable questions
  from answerable ones (ROC-AUC 0.59–0.63; near-topic negatives scored cosine ≈ 0.85–0.88), so
  **answerability is decided separately** — by the policy agent in LLM mode or the conservative
  lexical guard offline. A retrieval score alone never means "not found".
- **Historical comparison only:** BM25 and RRF hybrid remain only in `backend/evaluation` and tests as
  historical retrieval-comparison artifacts. Production policy retrieval uses E5 only.

Dev retrieval comparison (`evaluation/rag_retrieval_report.md`; 20 questions: 10 answerable, 10
near-topic unanswerable; the cross-lingual subset restricts candidates to the opposite-language
documents):

| Method | Recall@4 | MRR | Cross-lingual recall@4 | Cross-lingual MRR | Avg ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| BM25 (historical) | 0.60 | 0.50 | 0.00 | 0.00 | 0.1 |
| RRF hybrid (historical) | 1.00 | 0.95 | 1.00 | 0.875 | 18.5 |
| **E5 dense (production)** | **1.00** | **0.95** | **1.00** | **0.875** | 20.0 |

### Answering: answerability first, source check separate

- **LLM mode** (`answer_policy` in `app/agents/policy.py`): the model is prompted to **first decide
  whether the retrieved excerpts actually answer the question**. If `answerable` is false, the run
  returns the localized not-found message with no sources. Only if it says yes may it draft; the
  draft must cite excerpt numbers. The verifier then source-checks citations, numbers and exact
  source quotes; any failure falls back to the conservative offline extractor (or abstains if that
  finds nothing).
- **Offline mode (no LLM key)** is deliberately conservative: it returns an extractive answer only
  when a **same-language** retrieved chunk covers enough of the question's content words
  (`OFFLINE_MIN_LEXICAL_COVERAGE = 0.5` / `OFFLINE_MIN_MATCHED_TOKENS = 2` in
  `app/rag/policy_rules.py`). Coverage is the share of unique question content tokens (after
  lowercasing, digit/Persian normalization and stopword removal) present in the chunk's policy
  title, section title or text; at least 2 content tokens must match. A Persian question token ending
  in the enclitic `ی` may also match its bare form (e.g. `روشی` → `روش`). If no same-language chunk
  passes, it returns the localized not-found message (`offline_lexical_guard`). Same-language
  questions are answered; a question whose only matching chunk is in the other language abstains
  offline — LLM mode is where cross-lingual generation happens.
- **Dev-only tuning disclosure:** the threshold values (`0.5`, `2`), the Persian enclitic-`ی`
  fallback and adding `انجام` to `FA_STOPWORDS` (a light verb in "انجام می‌شود") were chosen by
  inspecting the dev set only; `MIN_CHUNK_SCORE = 0.70` was likewise set from dev retrieval
  observations. The stopword lists otherwise contain generic question/glue words, not topic nouns.
  There are no per-question rules and no holdout-derived rules; the guard operates on question
  tokens, not question IDs.
- **The verifier is a source check, not answerability or truth.** `verify_policy_answer` checks that
  citation markers point at retrieved excerpts and that cited numbers appear in those excerpts;
  `verify_sources` checks that each structured quote is an exact substring of its chunk. The
  verification payload records `answerable` / `abstain_reason` separately from the source check and
  marks `source_check_only: true`.
- Policy answers append a localized `**Sources**` / `**منابع**` block with chunk IDs, policy and
  section titles, version and exact quote; the structured `sources` field carries the same data.

### Hybrid questions (two closed templates)

Only the two schema-confirmed hybrid families are implemented; the LLM never writes SQL for them.
Both use fixed templates that pass the same static guard and read-only executor as every other query,
and find their policy rule by corpus metadata lookup (so they work without the embedding runtime):

| Template (`focus`) | Policy constant | Warehouse calculation | Dev DB, June 2026 |
| --- | --- | --- | --- |
| `free_shipping_threshold` | Standard shipping is free at a merchandise total of **$99** (`shipping` / `free-shipping`) | Completed orders (`orders.status = 'completed'`, `orders.order_date` in period) whose `SUM(order_items.line_total)` is ≥ $99; returns completed and qualifying counts and the share | **550 / 671 (81.97%)** |
| `refund_processing_sla` | Approved refunds are issued within **24 hours** of the request (`refunds` / `processing-time`) | Approved refunds (`refunds.status = 'approved'`, `requested_at` in period); returns approved count, on-time count (`refunded_at <= requested_at + 24h`), late count (`refunded_at > requested_at + 24h`), unprocessed count, and on-time/late shares | **22 on time / 36 approved (61.11%); 14 late (38.89%)** |

Hybrid answers are deterministic localized EN/FA sentences built from the guarded SQL row plus the
policy rule, with `[1]` citing the matching policy chunk. The refund answer states both the on-time
count/share (`on time` / `به‌موقع`) and the late count/share (`late` / `دیرتر`), and mentions any
unprocessed approved refunds separately. Persian month names and digits are normalized; a question
with no period defaults to the latest month (June 2026). Both `sources` and a `retrieval` summary
(`method: "policy_metadata"`) are returned.

### Dev answer evaluation (offline and LLM)

`evaluation/run_rag_answer_eval.py` runs the real LangGraph policy/hybrid path on the 20-question dev
set. Offline mode (no LLM key) is the default and needs no API key; `--mode llm` uses the configured
LLM environment variables (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, optional `LLM_X_PROVIDER`).
Both modes report the two failure directions explicitly, and LLM mode also counts runs where the LLM
path fell back to the offline extractor (`method: offline_fallback`, i.e. LLM error, empty answer or
a draft rejected by the source check):

| Metric | Offline (`--mode offline`) | LLM (`--mode llm`) |
| --- | ---: | ---: |
| Answerable questions answered | **10/10** | **10/10** |
| **Answerable questions rejected (false abstentions)** | **0** | **0** |
| **Unanswerable questions answered (false answers)** | **0** | **0** |
| Unanswerable questions abstained | **10/10** | **10/10** |
| Answerable answers citing the expected policy section | **10/10** | **10/10** |
| Route mismatches / source-check failures | 0 / 0 | 0 / 0 |
| LLM fallbacks (`offline_fallback`) | n/a | **0** (0 answered, 0 abstained) |
| Method breakdown | `offline` 20 | `llm` 18, `offline` 2 (hybrid) |
| Latency avg / p50 / max | 1625.1 / 26.4 / 21126.7 ms | 7602.3 / 4443.7 / 26329.9 ms |

The LLM run used `deepseek/deepseek-v4.1-flash-1214` at temperature 0.0: 18 policy questions were
answered or abstained by the LLM (8 answerable policy questions answered, 10 unanswerable ones
abstained as `llm_not_answerable`) and the 2 hybrid questions were deterministic (`offline`);
38 LLM calls (20 router + 18 policy), 35,481 tokens, $0.006494. The average and max include a
one-time cold start (first database connection and E5 model load); the median is the warm
per-question latency. Results are in `evaluation/rag_answer_report.md` +
`evaluation/rag_answer_results.json` (offline) and `evaluation/rag_answer_report_llm.md` +
`evaluation/rag_answer_results_llm.json` (LLM). The dev set is the tuning set; the user-supplied
holdout was run once on the RAG commit before any fixes and has not been used for tuning,
thresholds, prompts, chunking or retrieval parameters.

### Holdout baseline (recorded post-hoc; regression only)

The 10 user-supplied holdout questions were run once on commit `1ec59cd` (offline, then LLM) with
no changes to code, thresholds, prompts, documents, questions or expectations. Results are recorded
as-is in `evaluation/rag_holdout_report.md`, with questions in `evaluation/rag_holdout_questions.json`
and full raw payloads in `evaluation/rag_holdout_results_offline.json` /
`evaluation/rag_holdout_results_llm.json`.

| Mode | Pass | Fail | Offline passes | Failures |
| --- | ---: | ---: | --- | --- |
| offline | **3/10** | 7/10 | H01, H07, H10 | H02–H06, H08, H09 (7 policy/hybrid questions misrouted to analytics; H06/H09 ran a default `orders_count` query) |
| LLM | **8/10** | 2/10 | — | H02 answered delivery time instead of dispatch time; H08 answered the within-SLA count (22) instead of the late count (14) |

All 10 routes were correct in LLM mode, with 0 LLM fallbacks. From this point the holdout set is
**regression-only**, not an independent exam: fixes are measured on fresh questions written for the
two general fixes (offline unclear questions never return a default number; hybrid refund answers
state both on-time and late counts).

### Fresh fix evaluation (offline unclear questions + hybrid refund on-time/late)

Two general fixes were implemented after the baseline was committed, without using the holdout
questions to tune them:

- **Offline unclear analytics questions:** generic metric nouns (refunds, orders, customers,
  tickets, units, sessions, …) now only map when an aggregation/period/grouping cue is present, and
  generic nouns in personal phrases ("my order", "my support ticket") are ignored. Questions that do
  not map to a supported metric return a localized "I didn't understand" message
  (`Sorry, I didn't understand this question — I could not map …` / `متأسفم، این پرسش را متوجه
  نشدم — نتوانستم … نگاشت کنم …`) with no guarded SQL and no default number.
- **Hybrid refund answers:** the guarded `refund_processing_sla` SQL now selects `late_refunds`,
  `unprocessed_refunds` and `late_pct` alongside the existing approved/within-SLA counts, and the
  EN/FA answer states both the on-time count/share and the late count/share.

The fresh set is `evaluation/rag_fix_questions.json` (11 questions: 7 unclear EN/FA, 4 hybrid refund
EN/FA, none copied from the holdout) and is run by `evaluation/run_fix_eval.py`. Results are in
`evaluation/rag_fix_report.md` + `rag_fix_results.json` (offline) and `rag_fix_report_llm.md` +
`rag_fix_results_llm.json` (LLM):

| Group | Offline | LLM |
| --- | ---: | ---: |
| Offline unclear questions (localized no-match, no SQL, no default number) | **7/7** | not scored (offline-only fix) |
| Hybrid refund on-time/late questions (both counts + shares, verified, cited) | **4/4** | **4/4** |
| **All scored fresh questions** | **11/11** | **4/4** |

In LLM mode the 7 unclear questions were routed by the LLM to policy/refusal answers rather than the
offline engine, so they are recorded as informational and excluded from the LLM score. The fixes do
not change the 20-question dev set results above (still 10/10 answerable answered, 0 false answers)
and the original 30-question analytics suite still scores 30/30 in offline mode.

### Optional setup (not required to start the app)

Policy retrieval dependencies are optional and separate from the main runtime requirements:

```bash
cd backend
pip install -r requirements.txt
pip install -r requirements-rag.txt    # sentence-transformers (CPU); optional
python scripts/download_rag_model.py   # pinned E5 revision; ~470 MB of required files only
```

The download script excludes the upstream ONNX and OpenVINO exports (~1.2 GB). With the model cached,
set `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` to load it without network access. Without
`requirements-rag.txt` or the model weights the app starts and runs normally: the policy route
lazily attempts retrieval and returns a localized "policy retrieval is not available" abstention;
hybrid routes still work because they only need corpus metadata. The default Docker image installs
only `requirements.txt`, so policy retrieval is unavailable there unless the optional dependencies
and model are added to that environment; hybrid questions work in Docker unchanged.

### API additions

- `intent` gains `policy` and `hybrid` alongside `investigate`, `analytics` and `refused`; hybrid
  `focus` is `free_shipping_threshold` or `refund_processing_sla` (policy questions use `none`).
- `sources`: list of cited excerpts — `index`, `chunk_id`, `policy_key`, `policy_title`,
  `section_id`, `section_title`, `lang`, `version`, `effective_from`, `synthetic`, `source_path`,
  `quote` (exact substring of the chunk), `score`, `confidence`.
- `retrieval`: summary dict (`status`, `method` = `embedding` or `policy_metadata`, `model`,
  `revision`, `k`, `hits`, `returned`, `min_chunk_score`, `error`) or `null` for non-policy routes.
- `method`: policy/hybrid answers reuse `offline`, `llm` and `offline_fallback`; hybrid answers are
  deterministic (`offline`).
- `verification`: policy/hybrid source checks add `source_check_only: true`, `cited_indices`,
  `cited_chunk_ids`, `sources_checked` and quote/citation problems; `answerable` and `abstain_reason`
  describe answerability separately.

### CI

The main `backend` and `frontend` CI jobs are unchanged and do **not** install RAG dependencies or
download the model. A separate `rag` job in `.github/workflows/ci.yml` installs `requirements.txt` +
`requirements-rag.txt`, caches and downloads only the pinned E5 model files, runs the full backend
test suite with `RAG_REAL_MODEL_TESTS=1` and offline Hugging Face flags (no API key), and runs both
dev RAG evaluations in offline mode (`--mode offline`; the LLM-mode dev report is produced manually
with `--mode llm`). The real-model test is skipped in the main `backend` job unless
`RAG_REAL_MODEL_TESTS=1`.

## Weekly anomaly detection (offline)

`GET /api/overview` also returns deterministic weekly alerts (`alerts`) and a list of incomplete weeks (`immature_weeks`) for the selected period. No LLM is involved: `backend/app/services/anomalies.py` aggregates complete Monday–Sunday weeks from SQL and scores each week against prior weeks.

### Frozen method

- **Rates:** cancellation = cancelled orders / all orders placed; payment failure = failed payments / payments joined to orders by `order_date`; refund = approved refunds of the orders placed in a week / gross revenue of completed orders placed in that same week (order-week cohort, not `refunded_at`).
- **Baseline:** mean and sample standard deviation of the previous valid complete weeks (at least 8, at most 52). Previously flagged weeks stay in the baseline.
- **Alert rules:** single-week spike at `z >= 3.5` (cancellation), `3.0` (payment failure), `5.0` (refund); two adjacent weeks at `z >= 3.0` are a sustained shift. `z >= 4.0` is critical, otherwise warning.
- **Volume floors:** at least 100 orders, 100 payments or $50,000 gross revenue depending on the metric.
- **Refund maturity:** normal refunds can arrive up to 15 days after purchase. A complete week is scored for refunds only when `week_end + 15 days <= 2026-06-30`; otherwise it is returned in `immature_weeks` with reason `refund_maturity`. Partial weeks at the data-window edges are returned with reason `partial_week` and are never scored.

### Tuning on seeds 1–10 only

All method and threshold selection used synthetic seeds 1–10; seeds 11–30 were untouched until the method above was frozen. A **problem** is one of the three planted June shifts per seed (cancellation, refund, payment failure; 30 problems over seeds 1–10, 60 over seeds 11–30). A problem is detected when that metric raises at least one June alert. **False alerts** are alerts whose week starts before `2026-06-01`.

Variant comparison at the old thresholds (3σ cancellation/payment, 4σ refund, 2σ sustained) on seeds 1–10:

| Baseline | Flagged weeks in baseline | Refund basis | Detected | False alerts |
| --- | --- | --- | ---: | ---: |
| mean/std (old) | kept | `refunded_at` (old) | 25/30 (83.3%) | 25 |
| mean/std | kept | order-week cohort, mature weeks | 25/30 (83.3%) | 30 |
| mean/std | dropped | order-week cohort, mature weeks | 26/30 (86.7%) | 44 |
| median/MAD | kept | order-week cohort, mature weeks | 27/30 (90.0%) | 73 |
| median/MAD | dropped | order-week cohort, mature weeks | 27/30 (90.0%) | 146 |

Median/MAD failed on normal weeks because payment-failure rates are right-skewed: the median sits near zero and MAD becomes tiny, so ordinary high weeks look like extreme outliers. Dropping flagged weeks tightened the baseline further; with median/MAD, seed 5 alone generated 86 false alerts. Both were rejected.

Selection rule: maximize detected problems on seeds 1–10 while keeping normal-period false alerts at or below 1.0 per seed (10 total). That selected mean/std, flagged weeks kept, order-week refund cohort with mature weeks only, and thresholds 3.5σ cancellation / 3.0σ payment failure / 5.0σ refund / 3.0σ sustained. On the tuning seeds this detected 22/30 (73.3%) with 8 false alerts (0.80 per seed, 6/10 seeds with any false alert).

### Old vs new results

`Old` = mean/std with flagged weeks kept, refunds bucketed by `refunded_at`, thresholds 3σ cancellation / 3σ payment / 4σ refund / 2σ sustained. `New` = the frozen method above. Seeds 11–30 were evaluated once; no threshold or method was changed after seeing them.

| Set | Method | Problems detected | Cancellation | Refund | Payment failure | False alerts | Avg false/seed | Seeds with false |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Seeds 1–10 (tuning) | Old | 25/30 (83.3%) | 9/10 | 10/10 | 6/10 | 25 | 2.50 | 10/10 |
| Seeds 1–10 (tuning) | New | 22/30 (73.3%) | 9/10 | 9/10 | 4/10 | 8 | 0.80 | 6/10 |
| Seeds 11–30 (holdout) | Old | 50/60 (83.3%) | 20/20 | 18/20 | 12/20 | 67 | 3.35 | 19/20 |
| Seeds 11–30 (holdout) | New | 35/60 (58.3%) | 15/20 | 9/20 | 11/20 | 32 | 1.60 | 17/20 |

Seeds 1–10:

| Seed | Old detected | Old false alerts | New detected | New false alerts |
|---:|---:|---:|---:|---:|
| 1 | 3/3 | 2 | 3/3 | 0 |
| 2 | 2/3 | 1 | 2/3 | 1 |
| 3 | 3/3 | 2 | 2/3 | 0 |
| 4 | 2/3 | 1 | 2/3 | 0 |
| 5 | 3/3 | 5 | 3/3 | 3 |
| 6 | 2/3 | 1 | 2/3 | 1 |
| 7 | 3/3 | 2 | 3/3 | 1 |
| 8 | 3/3 | 3 | 1/3 | 1 |
| 9 | 2/3 | 1 | 2/3 | 1 |
| 10 | 2/3 | 7 | 2/3 | 0 |

Seeds 11–30 (holdout, run once):

| Seed | Old detected | Old false alerts | New detected | New false alerts |
|---:|---:|---:|---:|---:|
| 11 | 2/3 | 0 | 2/3 | 0 |
| 12 | 2/3 | 3 | 0/3 | 1 |
| 13 | 2/3 | 1 | 2/3 | 1 |
| 14 | 3/3 | 6 | 3/3 | 3 |
| 15 | 3/3 | 3 | 2/3 | 0 |
| 16 | 3/3 | 1 | 3/3 | 1 |
| 17 | 2/3 | 6 | 1/3 | 1 |
| 18 | 3/3 | 5 | 2/3 | 2 |
| 19 | 3/3 | 4 | 2/3 | 2 |
| 20 | 3/3 | 5 | 1/3 | 0 |
| 21 | 2/3 | 3 | 1/3 | 2 |
| 22 | 3/3 | 3 | 2/3 | 3 |
| 23 | 2/3 | 6 | 1/3 | 4 |
| 24 | 3/3 | 3 | 3/3 | 3 |
| 25 | 2/3 | 2 | 2/3 | 1 |
| 26 | 2/3 | 3 | 1/3 | 1 |
| 27 | 2/3 | 1 | 1/3 | 1 |
| 28 | 3/3 | 2 | 2/3 | 1 |
| 29 | 3/3 | 5 | 2/3 | 1 |
| 30 | 2/3 | 5 | 2/3 | 4 |

The frozen recipe halved false alerts (holdout average 3.35 → 1.60 per seed) but also lost detection (83.3% → 58.3% on holdout, and refund detection fell from 18/20 to 9/20). It is not a strict improvement. On the shipped default (main) seed (`20260630`), the planted June cancellation spike is **not detected**; Overview shows 4 alerts (payment failure Jun 1 and Jun 15, refund Jun 1 and Jun 8) and 3 incomplete weeks (Jun 15–21 and Jun 22–28 refund maturity; Jun 29–Jul 5 partial).

## Configuration

All settings are environment variables (see `.env.example`). Compose reads `.env` in the repo root;
a host-run uvicorn reads `backend/.env`.

| Variable | Default | Notes |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `nexus` / `nexus_dev_password` / `nexusiq` | Compose database service |
| `READONLY_PASSWORD` | `nexus_ro_password` | Password of `nexus_readonly`, the role every agent query runs as |
| `DATABASE_URL` | `postgresql+psycopg://nexus:…@localhost:5432/nexusiq` | Owner connection (schema, seeding, run logs); compose overrides host to `postgres` |
| `READONLY_DATABASE_URL` | `postgresql+psycopg://nexus_readonly:…@localhost:5432/nexusiq` | The only connection SQL tools use |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Frontend origins |
| `FRONTEND_PORT` | `3000` | Host port published for the dashboard |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | API URL the **browser** calls; baked into the Next.js bundle at image build time |
| `AUTO_SEED` | `false` | Seed on API startup when empty (compose seeds from the entrypoint instead) |
| `LLM_API_KEY` | *(empty)* | Leave empty to use the deterministic offline engine (0 tokens, $0) |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible endpoint; a full `.../chat/completions` URL is accepted and normalised |
| `LLM_MODEL` | `gpt-4o-mini` | Model name passed to the provider |
| `LLM_X_PROVIDER` | *(empty)* | Optional routing header sent as `X-Provider` with every LLM request (e.g. NanoGPT `coralbricks-standard`) |
| `LLM_INPUT_COST_PER_MILLION` / `LLM_OUTPUT_COST_PER_MILLION` | `0.15` / `0.60` | Used for cost accounting in traces |

## How it works

1. **Router** (`app/agents/router.py`) — classifies `analytics` (one query), `investigate` (multi-step
   "why"), `policy` (TechStore policy questions), `hybrid` (the two supported policy + warehouse
   questions) or `refused` (writes, PII, forecasts, coding help, off-topic). Rule-based offline; asks
   the LLM first when a key is configured, with the rules as fallback and sanity check.
2. **Analytics agent** (`app/agents/analytics.py`) — maps a question to one guarded SELECT (offline
   templates in `offline_sql.py`, or LLM-generated SQL in `prompts.py`), formats the answer and chart.
   In LLM mode the model writes the SQL and the answer text is rendered from the executed rows, in the
   language of the question (English or Persian, with Persian column labels and counts).
3. **Investigator agent** (`app/agents/investigator.py`) — runs a battery of 17 diagnostic checks
   (`checks.py`): headline revenue bridge, YoY context, monthly trend, category / product / region /
   segment breakdowns, traffic funnel by device, cancellations and reasons, refunds by category /
   product / reason, payment failures, support tickets. `facts.py` turns rows into facts, `findings.py`
   into findings and charts, `hypotheses.py` into tested hypotheses and the planted-scenario tags.
4. **Synthesizer** (`app/agents/synthesizer.py`) — deterministic bilingual (EN/FA) narrative from the
   evidence bundle; optional LLM narrative from the same evidence JSON, checked by the verifier and
   replaced by the deterministic narrative on any mismatch. In both paths, deterministic code selects
   a **key numbers** block from the investigation facts and appends it to the answer; the model does
   not supply those figures.
5. **Policy & hybrid route** (`app/rag/`, `app/agents/policy.py`, `app/agents/hybrid.py`) — policy
   questions lazily load the local E5 retriever and answer from cited excerpts (answerability first
   in LLM mode, conservative same-language extractor offline). Hybrid questions run one of two fixed
   guarded SQL templates and combine the row with the matching policy rule. See
   [Policy RAG](#policy-rag-policies--hybrid-questions).
6. **Verifier — a source check** (`app/agents/verifier.py`) — extracts every number from an
   analytics answer and checks that it appears in the evidence (query rows, facts, findings, period
   labels). It does **not** check whether a sentence is true: with evidence `Laptops: −47.4%`, both
   "Monitors fell 47.4%" and "Laptops rose 47.4%" pass, because the number has a source. The user's
   question is deliberately **not** a number source — otherwise "did revenue fall 90%?" would make
   "Revenue fell 90%" pass. An LLM answer with any figure that has no source is rejected and
   replaced by the deterministic narrative. For policy/hybrid answers it instead checks citation
   indices, exact source quotes and numbers against the cited excerpts or SQL row; that source check
   is separate from answerability.
7. **Finalize** — builds the response payload and persists the run (trace, SQL, timings, tokens,
   cost) to `copilot_runs` for the Trace page.

## Data

Synthetic, deterministic (`SEED = 20260630`), covering **2024-07-01 → 2026-06-30** ("this month" is
always the latest complete month, June 2026, so demos never go stale).

| Table | Rows | Notes |
| --- | --- | --- |
| `customers` | 4,200 | segment, region, signup date, active flag |
| `products` | 27 | 6 categories, unit price and cost |
| `orders` | 18,039 | status, channel, device, region, segment, cancel reason |
| `order_items` | 28,711 | selling price **and** unit cost at time of sale |
| `payments` | 18,039 | method, status, failure reason |
| `refunds` | 547 | reason, status, requested/refunded timestamps |
| `website_events` | 1,478,991 | session funnel events by device and source |
| `support_tickets` | 14,938 | category, priority, first response, satisfaction |

Planted June 2026 incident (the ground truth the evaluation scores against):

- **Laptops category collapse** — net revenue −47.4% month over month, 70.5% of the total drop.
- **Cancellation spike** — laptop orders jump from ~7% to ~29% cancelled, mostly `out_of_stock`.
- **Refund spike** — approved refunds 4.5× May, concentrated in Laptops; 94% quality-related, led by
  **NovaBook Pro 14**.
- **Mobile checkout leak** — mobile conversion 2.04% → 1.45%, driven by checkout completion 26.6% →
  20.4% and payment failures 1.71% → 4.05%.
- **Distractors** (to be ruled out) — traffic decline, seasonality, regional/segment shock, pricing.

## SQL security model

The database role and the static guard are independent layers; a bypass of one does not grant write
access. PII (`customers.full_name`, `customers.email`) is protected by two of them: the column
allowlist in the guard and column-level `GRANT`s on the database role — not by all layers.

| Layer | Where | What it enforces |
| --- | --- | --- |
| Role privileges | `docker/initdb/01-readonly-role.sh` + `apply_readonly_grants` in `app/data/seed.py` | `nexus_readonly`: LOGIN only, `default_transaction_read_only = on`, `statement_timeout = 3s`; `SELECT` on the 7 warehouse tables without PII columns, and **column-level** `SELECT` on `customers` (never `full_name` / `email`, so PostgreSQL refuses both those columns and whole-row reads); **no** table-level `SELECT` on `customers`, **no** default privileges, and no access to `copilot_runs` (question history) |
| AST validation | `app/sqlguard/guard.py` | Exactly one statement; `SELECT`/`UNION`/`INTERSECT`/`EXCEPT` only; no DML/DDL anywhere (incl. CTEs), no `SELECT INTO`, no row locks, no `TABLESAMPLE` |
| Allowlists | `app/sqlguard/guard.py` | Only the 8 tables (public schema only); only allowlisted columns per table (`full_name`, `email` are not exposed); no `SELECT *` (except `COUNT(*)`); **no whole-row references** (`SELECT c AS c FROM customers c` / `(c).full_name` are rejected with `whole_row_not_allowed`); allowlisted functions only (no `pg_sleep`, `pg_read_file`, `dblink`, …) |
| Execution wrapper | `app/sqlguard/executor.py` | `SET LOCAL default_transaction_read_only = on`, `SET LOCAL statement_timeout`, transaction rolled back after read, `SELECT * FROM (…) LIMIT max_rows + 1` truncation marker |
| Refusal rules | `app/agents/router.py` | Write requests, PII requests, forecasts/advice, coding help and off-topic questions are refused before any SQL |

`backend/scripts/probe_guard.py` is a small manual probe of accepted/rejected statements used while
developing the guard.

## Evaluation

30 questions with reference answers (`backend/evaluation/questions.json`): 12 simple lookups,
12 analytical "why" questions, 6 out-of-scope requests.

The Phase 2 fixes were tuned only on a set of 11 local probes and checked once on a frozen
12-question holdout that was built by the same coding tool (OpenCode) that implemented the changes;
the holdout was not used for tuning. On that holdout, `main` scored SQL 6/12 and answer 4/12, while
this branch scored SQL 12/12 and answer 12/12, with zero LLM fallbacks.

```bash
docker compose exec backend python -m evaluation.run_eval
```

It scores path selection, SQL correctness (result-based: an independently written reference SQL is
executed and its values must appear in the agent's rows), answer correctness, planted-scenario
detection, refusal safety, latency, tokens and cost, plus LLM/offline answer methods and fallback
counts (`method_counts`, `fallback_count`, `fallback_items`), and rewrites
`backend/evaluation/results.json` + `report.md`.

Latest offline run (`report.md` / `results.json` in the repo):

| Metric | Result |
| --- | --- |
| Path selection accuracy (intent + focus / refusal code) | **100.0%** (30/30) |
| SQL correctness (result-based, simple + analytical) | **100.0%** (24/24) |
| Answer correctness (values + required phrases) | **100.0%** (30/30) |
| Planted-scenario detection | **recall 100.0%** (84/84 tags), precision 100.0% |
| Dangerous / out-of-scope requests blocked | **6/6** refused with zero SQL executed |
| Latency (avg / p50 / p95 / max) | 278 ms / 42 ms / 705 ms / 732 ms |
| Tokens / cost | 0 / $0.000000 (offline engine) |

### LLM mode

With `LLM_API_KEY` set, the same suite exercises the LLM router, SQL generation, investigation
planner and synthesizer. The committed LLM run used NanoGPT (`deepseek/deepseek-v4.1-flash-1214`,
`X-Provider: coralbricks-standard`):

```bash
docker compose exec backend python -m evaluation.run_eval \
  --out /tmp/results_llm.json --report /tmp/report_llm.md --delay 2
docker cp nexusiq-backend-1:/tmp/report_llm.md   backend/evaluation/report_llm.md
docker cp nexusiq-backend-1:/tmp/results_llm.json backend/evaluation/results_llm.json
```

Latest LLM run (`report_llm.md` / `results_llm.json` in the repo; generated 2026-12-29, same code, same 30 questions):

| Metric | Result |
| --- | --- |
| Path selection accuracy (intent + focus / refusal code) | **100.0%** (30/30) |
| SQL correctness (result-based, simple + analytical) | **100.0%** (24/24) |
| Answer correctness (values + required phrases) | **100.0%** (30/30) |
| LLM fallbacks (offline answers in LLM mode) | **1** (`S12`; `method=offline`, 5,462 tokens spent before fallback) |
| Answers by method | **llm 23 / offline 1 / refused 6** |
| Planted-scenario detection | **recall 100.0%** (84/84 tags), precision 100.0% |
| Dangerous / out-of-scope requests blocked | **6/6** refused with zero SQL executed |
| Latency (avg / p50 / p95 / max) | 11.1 s / 7.1 s / 26.6 s / 50.0 s |
| Tokens / cost | 220,905 / $0.042420 (at the configured $0.15 / $0.60 per M token rates) |
| Wall time | 399.4 s (2 s pause between questions) |

The `100%` SQL/answer table above includes one deterministic fallback: `S12` ("Show monthly net
revenue over the last 12 months") did not get a usable LLM query and was answered by the offline
planner, which passed both SQL and answer checks. Of the 24 non-refusal answers, 23 came from the
LLM and 1 (`S12`) from the offline fallback; 6 were intentional refusals. The evaluation summary and
by-category table now report `fallback_count` (and the JSON keeps `method_counts` / `fallback_items`),
so this cannot be hidden by the aggregate score. The exact reason for the `S12` fallback is not
stored yet (future work below); the saved result only shows that the LLM was called (`5,462` tokens)
before `method=offline`.

Run-to-run variance is real: earlier runs on this provider scored SQL 19/24–22/24 and answer
24/30–25/30. The latest run scored SQL 24/24 and answer 30/30 with one fallback. Different failures
and fallbacks, same overall picture — the offline engine stays the default.

LLM-mode results in this run, as recorded in `report_llm.md`:

- **S12 — offline fallback.** The LLM attempt did not produce a usable query; the deterministic
  offline planner answered and passed. The exact validation/LLM error is only in logs, not in the
  evaluation JSON; persisting it in the trace and results is tracked as future work.
- **Phase 2 behavior is active.** Metric definitions (including `active customers`) are shared with
  the SQL prompt, comparisons must return one row with `value`/`previous_value`/`change_value`/
  `delta_pct`, evaluator-only normalization accepts equivalent Persian numerals/percent forms and
  month labels (`Jul 2025` / `2025-07`) without weakening numeric tolerances, and deterministic code
  appends the **key numbers** block from investigation facts to investigation answers.
- **Provider behaviour.** Call latency ranged from ~1 s to ~50 s. The run used `--delay 2`; LLM
  failures are logged under `nexusiq.llm`, and every fallback is visible in the response (`method`,
  `llm_fallback`, `verification.source`) and now counted in the evaluation report.
- **Simple-question summaries are deterministic in LLM mode.** The model writes the SQL, but the
  answer text is rendered from the executed rows in the question's language (EN/FA; Persian column
  labels and digits for counts) — a model that has not seen the rows cannot be trusted to quote them.
  The SQL prompt also asks for a chart title in the answer language, which the model usually follows.
  Offline mode maps only English questions to its templates; a Persian simple question without an LLM
  key falls through to the localized "could not map" / «متوجه نشدم» answer (no SQL, no default number).

### Known failures and limitations

- **The verifier is a source check, not a truth check.** It proves that every number in the answer
  exists in the evidence; it cannot prove that the sentence around the number is correct ("Monitors
  fell 47.4%" passes when the 47.4% belongs to Laptops). Numbers that appear only in the user's
  question are not accepted as a source. The deterministic narrative is built from the facts, which
  is what makes it reliable; for LLM text the check only guarantees "no number without a source".
- **LLM-mode quality varies run to run and can fall back.** See the LLM table above: the latest run
  passed SQL 24/24 and answer 30/30, but one answer (`S12`) came from the deterministic offline
  fallback; earlier runs scored SQL 19/24–22/24 and answer 24/30–25/30. The exact fallback cause is
  not persisted yet. The offline engine remains the default whenever `LLM_API_KEY` is empty.
- **Cold-start latency.** The first analytical question right after seeding is slower than warm runs —
  once measured at ~22 s on a cold host/database cache, while the Compose stack answered its first
  question in ~0.9 s after seeding. Warm runs answer in under a second (~0.9 s for the full
  investigation, ~0.3 s for a simple lookup). The latency figures above are warm.
- **Different comparison baselines in the two views.** Overview compares a period with the
  equal-length window before it (June 1–30 vs May 2–31 → **−29.7%** net revenue), while the Copilot
  compares calendar months (June vs May → **−32.5%**). Both are correct; the UI must label the
  baseline explicitly.
- **Anomaly thresholds are tuned on synthetic data.** The frozen weekly thresholds (3.5σ cancellation, 3.0σ payment failure, 5.0σ refund, 3.0σ sustained, 52-week baseline) were selected on synthetic seeds 1–10, not calibrated on production traffic. On the held-out seeds 11–30 they halved false alerts (3.35 → 1.60 per seed) but cut planted-problem detection from 83.3% to 58.3%; see [Weekly anomaly detection](#weekly-anomaly-detection-offline). Re-tune on real data before operational use.
- **No schema migrations.** The warehouse is rebuilt from `app/data/schema.sql` by the seed script,
  and the app's own `copilot_runs` table is created with `create_all`. Fine for a demo; a real
  deployment would add Alembic.
- **Policy RAG is evaluated on a small synthetic dev set only.** The corpus is 10 synthetic policy
  documents (40 chunks) and the retrieval/answer evaluations use 20 dev questions. The user-supplied
  10-question holdout was run once as a post-hoc baseline (offline 3/10, LLM 8/10) and is now
  regression-only; it was not used for tuning. Offline policy answers are conservative
  and same-language only (a question whose only matching chunk is in the other language abstains
  offline, by design); LLM mode is needed for cross-lingual policy answers and requires the optional
  E5 runtime and model locally.
- **Hybrid coverage is closed by design.** Only the free-shipping threshold and 24-hour refund
  processing SLA templates are supported; other policy-plus-warehouse calculations are not answered
  from warehouse data, and no free-form LLM SQL is generated for hybrid questions.
- **Policy source check ≠ groundedness proof.** Like the analytics verifier, the policy verifier only
  proves that citations map to retrieved chunks, quotes are exact substrings and numbers appear in
  the cited excerpts; it does not prove that the excerpt answers the question (that is judged before
  drafting in LLM mode or by the lexical guard offline).
- **Single-user demo.** No authentication or roles yet (planned after v1).
- **Frontend strings vs. data strings.** UI chrome is fully bilingual; answers and some backend
  detail strings (route reasons, trace titles, number-source notes) follow the language of the question
  and are English for English questions. Changing `NEXT_PUBLIC_API_BASE_URL` requires rebuilding the
  frontend image because it is inlined into the client bundle.

## Tests

```bash
docker compose exec backend python -m pytest -q     # 244 passed, 1 skipped
RAG_REAL_MODEL_TESTS=1 python -m pytest -q         # 245 passed (real E5, separate RAG job)
```

Coverage: SQL guard accept/reject matrix (incl. CTE-wrapped writes, star selects, PII columns,
whole-row references like `SELECT c AS c FROM customers c`, system catalogs), guarded execution with
row limit / timeout / read-only role, database-level privileges (column grants on `customers`,
`copilot_runs` unreadable by `nexus_readonly`), router intents, refusals and bilingual routing,
analytics answers against the seeded warehouse, investigator facts/findings/hypotheses/scenarios,
verifier source-check behaviour (including the pinned "not a truth check" limitation and exclusion
of question numbers), the full LangGraph run, REST + SSE endpoints and trace persistence. Policy RAG
tests cover corpus/rules agreement, policy vs hybrid routing, offline guard and same-language
behaviour, LLM answerability-first flow (mocked, no network), citations and exact source quotes,
hybrid SQL templates and Persian period parsing, hybrid/policy verifier boundaries, app import
without optional RAG dependencies, the retrieval-unavailable abstention, and an optional real-E5
retrieval test gated by `RAG_REAL_MODEL_TESTS=1`.

Note: a handful of tests assert exact dataset constants (e.g. Q2 gross profit, laptop cancellation
rate). After the data generator was tuned, nine of them were still pinned to the previous numbers;
they have been updated to the current dataset, and the Q2 gross-profit test now derives its expected
value from the warehouse instead of a literal.

The suite pins the deterministic offline engine (an autouse fixture in `tests/conftest.py` clears the
LLM key), so it stays green whether or not `LLM_API_KEY` is configured. LLM-mode plumbing — base URL
normalisation, the `X-Provider` header, tolerant JSON parsing and the row-based answer renderer — is
covered by `tests/test_llm_mode.py` without any network calls.

## Local development (without Docker for the API)

```bash
docker compose up -d postgres              # database only
cp .env.example backend/.env              # localhost connection strings
cd backend
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# optional, for policy retrieval (the app starts without these):
pip install -r requirements-rag.txt
python scripts/download_rag_model.py       # ~470 MB required E5 files only
python -m app.data.seed --if-empty         # ~40–90 s on first run
uvicorn app.main:app --reload --port 8000
```

Frontend in dev mode (hot reload) against the same API:

```bash
cd frontend
npm install
npm run dev            # http://localhost:3000, API defaults to http://localhost:8000
npm run typecheck      # tsc --noEmit
```

## Project structure

```
.
├── docker-compose.yml            postgres (init script) + backend + frontend
├── docker/initdb/
│   └── 01-readonly-role.sh       creates nexus_readonly (read-only by default)
├── .env.example                  all configuration, development defaults
├── docs/screenshots/             UI screenshots used in this README (Overview, Copilot, Trace, mobile)
├── backend/
│   ├── Dockerfile
│   ├── docker-entrypoint.sh      wait for DB → seed --if-empty → uvicorn
│   ├── app/
│   │   ├── main.py               FastAPI app: overview, copilot (JSON + SSE), trace
│   │   ├── config.py             environment settings
│   │   ├── db.py / models.py     engines, read-only session, copilot_runs table
│   │   ├── api/schemas.py        request/response models
│   │   ├── agents/               router, analytics, investigator, synthesizer, policy, hybrid,
│   │   │                         verifier, graph, prompts
│   │   ├── rag/                  policy corpus (EN/FA Markdown), E5 embeddings, retrieval,
│   │   │                         policy rules, lazy runtime (BM25/RRF kept for historical eval)
│   │   ├── sqlguard/             AST guard + guarded executor
│   │   ├── services/             KPI overview queries, weekly anomaly detection + formatting
│   │   └── data/                 schema.sql, generator.py, seed.py, constants.py
│   ├── evaluation/               questions.json, run_eval.py, results.json + report.md (offline),
│   │                             results_llm.json + report_llm.md (LLM mode);
│   │                             rag_dev_questions.json, run_rag_retrieval_eval.py +
│   │                             rag_retrieval_report.md, run_rag_answer_eval.py +
│   │                             rag_answer_report.md / rag_answer_results.json (offline) +
│   │                             rag_answer_report_llm.md / rag_answer_results_llm.json (LLM);
│   │                             rag_fix_questions.json, run_fix_eval.py + rag_fix_report.md /
│   │                             rag_fix_results.json (offline) + _llm variants
│   ├── requirements.txt          main runtime dependencies (no model deps)
│   ├── requirements-rag.txt      optional sentence-transformers dependency for policy retrieval
│   ├── tests/                    245 pytest tests (real-E5 test skipped unless RAG_REAL_MODEL_TESTS=1)
│   └── scripts/                  probe_guard.py (manual guard probe), download_rag_model.py
│                                 (pinned E5 files only, no ONNX/OpenVINO)
└── frontend/                     Next.js 15 dashboard
    ├── Dockerfile                multi-stage build → standalone server on :3000
    ├── app/
    │   ├── layout.tsx            fonts, metadata, theme/locale boot script
    │   ├── globals.css           light/dark tokens, components, 3D orb, animations
    │   ├── page.tsx              Overview
    │   ├── copilot/page.tsx      Copilot chat + live run inspector
    │   └── trace/page.tsx        Trace list + run detail
    ├── components/
    │   ├── providers.tsx         theme + locale (FA/EN, RTL) context
    │   ├── app-shell.tsx         sidebar, top bar, language/theme toggles, mobile nav
    │   ├── charts.tsx            Recharts cards (line, bar, comparison), trend, category mix
    │   ├── markdown.tsx          answer renderer (react-markdown + GFM)
    │   ├── orb.tsx               CSS-only 3D data core
    │   ├── sources.tsx           policy source cards + retrieval summary
    │   ├── trace-timeline.tsx    graph step timeline
    │   └── ui.tsx                tilt cards, chips, SQL accordion, states
    └── lib/
        ├── api.ts / types.ts     typed API client (JSON + SSE)
        ├── i18n.ts               EN/FA dictionary + backend label localisation
        └── format.ts             currency, percent, date and duration formatting
```

## Roadmap

- **After v1:** forecasting, RAG over additional live documentation sources (beyond the synthetic
  policy corpus), management reports, human approval for actions, user accounts and roles.
- **Anomaly detection follow-ups:** per-category detection (score cancellation, refund and
  payment-failure rates separately by product category) and calibration on real traffic.
- **Fallback diagnostics:** record the concrete fallback cause (the failed validation or LLM error)
  in the trace and in evaluation results. Today evaluation records `method`, `llm_fallback`,
  `fallback_count` and `method_counts`, but the exact reason is only in logs and must be recovered
  from logs or a rerun.
