# Policy RAG answer evaluation (dev)

Generated: 2027-01-01T11:33:26+00:00

This report evaluates the **answer path** (retrieval -> policy/hybrid answer -> source check) on the 20-question dev set in offline mode (no LLM key). It is separate from `rag_retrieval_report.md`, which compares retrievers. The user-supplied holdout was not used.

## Configuration

- Mode: `offline` (deterministic offline engine; no LLM key, 0 tokens)
- Policy retrieval: `intfloat/multilingual-e5-small` at revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`, top-k 4, CPU
- Hybrid templates: free_shipping_threshold, refund_processing_sla
- Dev set: 20 questions (10 answerable, 10 unanswerable)

## Headline counts

| Metric | Result |
| --- | ---: |
| Answerable questions answered | **10/10** |
| **Answerable questions rejected (false abstentions)** | **0** |
| **Unanswerable questions answered (false answers)** | **0** |
| Unanswerable questions abstained | **10/10** |
| Answerable answers citing the expected policy section | 10/10 |
| Route mismatches | 0 |
| Source-check failures on answered questions | 0 |
| Latency avg / p50 / max | 1583.21 / 20.21 / 21102.43 ms |

## Method breakdown

| Method | Questions |
| --- | ---: |
| `offline` | 20 |

## By question type

| Type | Answerable | Answered | Rejected | Unanswerable | False answers |
| --- | ---: | ---: | ---: | ---: | ---: |
| hybrid | 2 | 2 | 0 | 0 | 0 |
| policy | 8 | 8 | 0 | 0 | 0 |
| unanswerable | 0 | 0 | 0 | 10 | 0 |

## By language

| Lang | Answerable | Answered | Rejected | Unanswerable | False answers |
| --- | ---: | ---: | ---: | ---: | ---: |
| en | 5 | 5 | 0 | 5 | 0 |
| fa | 5 | 5 | 0 | 5 | 0 |

## Per-question results

| ID | Lang | Type | Route | Answered | Source match | Verification | Reason / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| D01 | en | policy | `policy/none` | yes | yes | verified | shipping-en#v2026-01#delivery-times |
| D02 | en | policy | `policy/none` | yes | yes | verified | returns-en#v2026-01#return-window |
| D03 | en | policy | `policy/none` | yes | yes | verified | warranty-en#v2026-01#coverage-period |
| D04 | en | hybrid | `hybrid/free_shipping_threshold` | yes | yes | verified | shipping-en#v2026-01#free-shipping |
| D05 | en | policy | `policy/none` | yes | yes | verified | cancellations-en#v2026-01#cancellation-window |
| D06 | fa | policy | `policy/none` | yes | yes | verified | shipping-fa#v2026-01#free-shipping |
| D07 | fa | policy | `policy/none` | yes | yes | verified | cancellations-fa#v2026-01#non-cancellable |
| D08 | fa | hybrid | `hybrid/refund_processing_sla` | yes | yes | verified | refunds-fa#v2026-01#processing-time |
| D09 | fa | policy | `policy/none` | yes | yes | verified | returns-fa#v2026-01#return-shipping |
| D10 | fa | policy | `policy/none` | yes | yes | verified | refunds-fa#v2026-01#refund-method |
| D11 | en | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D12 | en | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D13 | en | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D14 | en | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D15 | en | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D16 | fa | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D17 | fa | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D18 | fa | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D19 | fa | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |
| D20 | fa | unanswerable | `policy/none` | no | — | not_applicable | offline_lexical_guard |

## Failure details

- Answerable questions rejected: none.
- Unanswerable questions answered: none.
- LLM path fell back to offline: none (0).

## Notes and limitations

- Offline mode is deliberately conservative: an extractive answer is returned only when a same-language retrieved chunk lexically covers enough of the question's content words (`OFFLINE_MIN_LEXICAL_COVERAGE` / `OFFLINE_MIN_MATCHED_TOKENS`). Cross-lingual questions that retrieve the opposite-language chunk correctly still abstain offline; LLM mode is where cross-lingual policy answers are produced.
- Retrieval scores never decide not-found on their own: `MIN_CHUNK_SCORE` only discards clearly unrelated chunks; answerability is judged by the policy agent (LLM mode) or the conservative offline guard. In LLM mode the model is asked to judge answerability before drafting; the verifier then source-checks citations and numbers separately.
- The verifier is a source check, not answerability or truth: it checks that citation indices map to retrieved chunks, source quotes are exact substrings, and every number appears in the cited excerpts (or, for hybrids, the SQL row / cited policy excerpt).
- Latency includes a one-time cold start on the first requests (first database connection and local E5 model load); the median (p50) is the warm per-question latency.
- Hybrid answers are deterministic localized templates over the two closed, schema-confirmed families (free-shipping threshold and 24-hour refund SLA); their policy excerpt is found by corpus metadata lookup, so they work without the embedding runtime.
- Holdout questions were not used for tuning, thresholds, prompts, chunking or retrieval.
