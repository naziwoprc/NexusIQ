# Fresh fix evaluation (offline unclear questions + hybrid refund on-time/late)

Generated: 2027-01-01T15:21:56+00:00

This is the fresh question set written after the holdout baseline to measure the two general fixes. The holdout questions are not reused here and remain regression-only.

## Configuration

- Mode: `offline` (deterministic offline engine, no LLM key)
- Question set: `evaluation/rag_fix_questions.json` (11 fresh questions)

## Headline counts

| Group | Passed | Scored | Total |
| --- | ---: | ---: | ---: |
| Offline unclear questions | 7 | 7 | 7 |
| Hybrid refund on-time/late questions | 4 | 4 | 4 |
| **All fresh questions** | **11** | **11** | **11** |
| Latency avg / p50 / max | 1924.17 / 0.79 / 21092.86 ms |

## Per-question results

| ID | Lang | Kind | Route | Method | Passed | Problems | Answer excerpt |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F01 | en | unclear | `analytics/none` | offline | **yes** | — | Sorry, I didn't understand this question — I could not map it to one of the supported metrics. I ca… |
| F02 | en | unclear | `analytics/none` | offline | **yes** | — | Sorry, I didn't understand this question — I could not map it to one of the supported metrics. I ca… |
| F03 | en | unclear | `analytics/none` | offline | **yes** | — | Sorry, I didn't understand this question — I could not map it to one of the supported metrics. I ca… |
| F04 | en | unclear | `analytics/none` | offline | **yes** | — | Sorry, I didn't understand this question — I could not map it to one of the supported metrics. I ca… |
| F05 | fa | unclear | `analytics/none` | offline | **yes** | — | متأسفم، این پرسش را متوجه نشدم — نتوانستم آن را به یکی از معیارهای پشتیبانی‌شده نگاشت کنم. می‌توانم… |
| F06 | fa | unclear | `analytics/none` | offline | **yes** | — | متأسفم، این پرسش را متوجه نشدم — نتوانستم آن را به یکی از معیارهای پشتیبانی‌شده نگاشت کنم. می‌توانم… |
| F07 | fa | unclear | `analytics/none` | offline | **yes** | — | متأسفم، این پرسش را متوجه نشدم — نتوانستم آن را به یکی از معیارهای پشتیبانی‌شده نگاشت کنم. می‌توانم… |
| F08 | en | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | Under the TechStore refund policy, approved refunds are issued within 24 hours of the refund reques… |
| F09 | fa | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | طبق سیاست بازپرداخت TechStore، بازپرداخت‌های تأییدشده حداکثر تا 24 ساعت پس از ثبت درخواست بازپرداخت… |
| F10 | en | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | Under the TechStore refund policy, approved refunds are issued within 24 hours of the refund reques… |
| F11 | fa | hybrid_refund | `hybrid/refund_processing_sla` | offline | **yes** | — | طبق سیاست بازپرداخت TechStore، بازپرداخت‌های تأییدشده حداکثر تا 24 ساعت پس از ثبت درخواست بازپرداخت… |

## Notes

- The offline unclear checks require an `analytics` route, no guarded SQL executed, no default number in the answer, and the localized no-match wording. Fix 1 targets the offline engine, so these questions are scored only in offline mode; in LLM mode they are recorded as informational and excluded from the score.
- The hybrid refund checks require route `hybrid/refund_processing_sla`, the expected period, guarded SQL selecting approved/within-SLA/late counts and shares, a verified answer with both counts/shares, the localized on-time/late wording (`on time`/`late` or `به‌موقع`/`دیرتر`), and the cited refund policy chunk.
- This set was not used for tuning: the fixes were implemented before the fresh run and parameters/thresholds/prompts were not changed on its results.
